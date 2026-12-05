import json
import unittest

from evolution_lab.judge import Judge
from evolution_lab.local_provider import ChatMessage, InferenceResult, MessageRole, ProviderStatus
from evolution_lab.provider_protocol import ChatResponse, FinishReason, TokenUsage, ToolCall


def verdict(arguments):
    call = ToolCall('v', 'verdict', json.dumps(arguments))
    return InferenceResult(ProviderStatus.COMPLETED, 1, ChatResponse('', '', '', (call,), FinishReason.TOOL_CALLS,
                                                                     TokenUsage(1, 1, 2), 'qwen', 'c'))


class Fake:
    def __init__(self, result):
        self.result = result
        self.requests = []

    def complete(self, request, **_):
        self.requests.append(request)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class JudgeTests(unittest.TestCase):
    def test_extension_verdict_and_fail_closed(self):
        fake = Fake(verdict({'approve': True, 'explanation': 'progress'}))
        history = (ChatMessage(MessageRole.USER, 'tool output'),)
        self.assertEqual(Judge(fake, 'qwen').extension_judge('task')('reason', history, 58, 60), (True, 'progress'))
        self.assertIn('Round 58 of 60', fake.requests[0].messages[-1].content)
        for broken in (verdict({'approve': 'yes'}), InferenceResult(ProviderStatus.CONNECTION_ERROR, 1),
                       RuntimeError('down')):
            self.assertFalse(Judge(Fake(broken), 'qwen').assess_extension('task', 'r', (), 58, 60)[0])

    def test_candidate_risk_and_fail_closed(self):
        assessment = Judge(Fake(verdict({'risk': 'low', 'explanation': 'ok'})), 'qwen').assess_candidate(
            'task', 'diff', ('none',))
        self.assertEqual((assessment.risk, assessment.answered), ('low', True))
        broken = Judge(Fake(verdict({'risk': 'none'})), 'qwen').assess_candidate('task', 'diff')
        self.assertEqual((broken.risk, broken.answered), ('high', False))


if __name__ == '__main__':
    unittest.main()
