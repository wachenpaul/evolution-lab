import http.client
import json
import os
import socket
from tempfile import TemporaryDirectory
import unittest

from evolution_lab.local_provider import ChatMessage, InferenceResult, MessageRole, ProviderStatus
from evolution_lab.model_channel import (EXTENSION_TOOL, ChannelConfig, ChannelSession, ModelChannel, RoundRules,
                                         SessionClosed)
from evolution_lab.provider_protocol import ChatResponse, FinishReason, TokenUsage, ToolCall


def answer(content='ok', calls=()):
    reason = FinishReason.TOOL_CALLS if calls else FinishReason.STOP
    return InferenceResult(ProviderStatus.COMPLETED, 1,
                           ChatResponse(content, '', '', tuple(calls), reason, TokenUsage(10, 5, 15), 'qwen', 'c'))


class Fake:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def complete(self, request, *, deadline=None, cancellation=None):
        self.requests.append(request)
        return self.answers.pop(0) if self.answers else answer()


USER = (ChatMessage(MessageRole.USER, 'task'),)


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__('localhost')
        self.unix_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(self.unix_path)


class ModelChannelTests(unittest.TestCase):
    def test_status_rules_and_round_limit(self):
        fake = Fake()
        session = ChannelSession(fake, ChannelConfig('qwen', rules=RoundRules(rounds=2, hard_rounds=3, extension_window=1)))
        session.complete(USER, ())
        request = fake.requests[0]
        self.assertIn('hard maximum 3', request.messages[-1].content)
        self.assertIn('Round 1 of 2', request.messages[-1].content)
        self.assertEqual(request.messages[0].role, MessageRole.SYSTEM)
        self.assertEqual(request.tools[-1].name, EXTENSION_TOOL)
        session.complete(USER, ())
        with self.assertRaises(SessionClosed):
            session.complete(USER, ())

    def test_extension_is_answered_by_the_kernel_and_judge(self):
        ask = ToolCall('x', EXTENSION_TOOL, json.dumps({'reason': 'tests almost pass'}))
        fake = Fake(answer(calls=[ask]), answer('done'))
        judged = []
        session = ChannelSession(fake, ChannelConfig('qwen', rules=RoundRules(rounds=1, extension_rounds=2,
                                                                               hard_rounds=3, extension_window=1)),
                                 judge=lambda reason, history, rnd, limit: (judged.append(reason) or True, 'fine'))
        result = session.complete(USER, ())
        self.assertEqual(result.response.content, 'done')
        self.assertEqual((session.round, session.limit), (2, 3))
        self.assertEqual(judged, ['tests almost pass'])
        self.assertIn('Extension approved', fake.requests[1].messages[-1].content)

    def test_extension_outside_the_window_is_refused(self):
        ask = ToolCall('x', EXTENSION_TOOL, json.dumps({'reason': 'more'}))
        fake = Fake(answer(calls=[ask]), answer('done'))
        session = ChannelSession(fake, ChannelConfig('qwen'), judge=lambda *a: (True, 'yes'))
        session.complete(USER, ())
        self.assertEqual(session.limit, 60)
        self.assertIn('Extension refused', fake.requests[1].messages[-1].content)

    def test_old_tool_results_are_shortened_but_recent_rounds_stay(self):
        history = [ChatMessage(MessageRole.USER, 'task')]
        for index in range(30):
            call = ToolCall(f'c{index}', 'bash', '{}')
            history += [ChatMessage(MessageRole.ASSISTANT, None, (call,)),
                        ChatMessage(MessageRole.TOOL, 'x' * 3000, (), f'c{index}')]
        fake = Fake()
        ChannelSession(fake, ChannelConfig('qwen', completion_limit=100, context_tokens=25_000)).complete(
            tuple(history), ())
        tools = [m.content for m in fake.requests[0].messages if m.role is MessageRole.TOOL]
        self.assertTrue(tools[0].startswith('[Result of round 1 shortened]'))
        self.assertTrue(all(len(content) >= 3000 for content in tools[-20:]))

    def test_unix_socket_speaks_openai_json_and_reports_session_end(self):
        call = ToolCall('t1', 'bash', '{"command": "ls"}')
        fake = Fake(answer('', [call]))
        with TemporaryDirectory() as directory:
            path = os.path.join(directory, 'model.sock')
            session = ChannelSession(fake, ChannelConfig('qwen', rules=RoundRules(rounds=1, hard_rounds=1, extension_window=1)))
            with ModelChannel(session, path):
                body = {'model': 'anything', 'messages': [{'role': 'user', 'content': 'hi'}],
                        'tools': [{'type': 'function', 'function': {'name': 'bash', 'parameters': {}}}]}
                for expected in (200, 409):
                    connection = UnixConnection(path)
                    connection.request('POST', '/v1/chat/completions', json.dumps(body),
                                       {'Content-Type': 'application/json'})
                    response = connection.getresponse()
                    payload = json.loads(response.read())
                    self.assertEqual(response.status, expected)
                    if expected == 200:
                        self.assertEqual(payload['choices'][0]['message']['tool_calls'][0]['function']['name'], 'bash')
                        self.assertEqual(payload['choices'][0]['finish_reason'], 'tool_calls')
            self.assertFalse(os.path.exists(path))


if __name__ == '__main__':
    unittest.main()
