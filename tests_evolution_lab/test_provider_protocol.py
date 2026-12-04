import json
import unittest

from evolution_lab.provider_protocol import (
    ChatStreamParser,
    FinishReason,
    StreamProtocolError,
    TokenUsage,
)


def event(obj, newline=b'\n'):
    data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
    return b'data: ' + data + newline * 2


def choice(delta=None, finish=None, **metadata):
    return {'choices': [{'index': 0, 'delta': delta or {}, 'finish_reason': finish}], **metadata}


def tool(index, *, call_id=None, name=None, arguments=None, kind=None):
    part = {'index': index, 'function': {}}
    if call_id is not None:
        part['id'] = call_id
    if name is not None:
        part['function']['name'] = name
    if arguments is not None:
        part['function']['arguments'] = arguments
    if kind is not None:
        part['type'] = kind
    return part


DONE = b'data: [DONE]\n\n'


class ChatStreamTests(unittest.TestCase):
    def test_fragmented_unicode_sse_with_mixed_line_endings_and_usage(self):
        parser = ChatStreamParser(expected_model='local-model')
        data = (b'\xef\xbb\xbf: heartbeat\r\n\r\n'
                + event(choice({'role': 'assistant'}, model='local-model', id='reply'), b'\r')
                + b'data: {"choices":\r\ndata: [{"delta": {"reasoning": "'
                + 'Prüfung ✓'.encode() + b'"}}]}\r\n\r\n'
                + event(choice({'content': 'résultat'}, finish='stop'), b'\r\n')
                + event({'choices': [], 'usage': {'prompt_tokens': 5, 'completion_tokens': 3,
                                                 'prompt_tokens_details': {'cached_tokens': 0}}})
                + DONE)
        output_chunks = sum(parser.feed(bytes([byte])) for byte in data)
        result = parser.response()
        self.assertEqual(output_chunks, 2)
        self.assertTrue(parser.done)
        self.assertEqual((result.model, result.completion_id), ('local-model', 'reply'))
        self.assertEqual(result.content, 'résultat')
        self.assertEqual(result.reasoning, 'Prüfung ✓')
        self.assertEqual(result.finish_reason, FinishReason.STOP)
        self.assertEqual(result.usage, TokenUsage(prompt_tokens=5, completion_tokens=3,
                                                  cached_prompt_tokens=0))

    def test_interleaved_function_fragments_are_returned_in_index_order(self):
        parser = ChatStreamParser()
        parser.feed(event(choice({'tool_calls': [tool(1, call_id='b', name='read', arguments='{}'),
                                                tool(0, call_id='a', name='look_', arguments='{"x":',
                                                     kind='function')]})))
        parser.feed(event(choice({'tool_calls': [tool(0, name='up', arguments='"✓"}')]})))
        parser.feed(event(choice(finish='tool_calls')) + DONE)
        result = parser.response()
        self.assertEqual(result.finish_reason, FinishReason.TOOL_CALLS)
        self.assertEqual([call.id for call in result.tool_calls], ['a', 'b'])
        self.assertEqual(result.tool_calls[0].name, 'look_up')
        self.assertEqual(result.tool_calls[0].decode_arguments(), {'x': '✓'})
        self.assertEqual(result.tool_calls[1].decode_arguments(), {})
        self.assertIsNone(result.usage)

    def test_incomplete_tools_are_never_returned_after_length_or_filter(self):
        for reason in (FinishReason.LENGTH, FinishReason.CONTENT_FILTER):
            with self.subTest(reason=reason):
                parser = ChatStreamParser()
                parser.feed(event(choice({'tool_calls': [tool(0, call_id='a', arguments='{')],
                                          'refusal': 'filtered'}, finish=reason)) + DONE)
                result = parser.response()
                self.assertEqual(result.finish_reason, reason)
                self.assertEqual(result.refusal, 'filtered')
                self.assertEqual(result.tool_calls, ())

    def test_missing_finish_or_done_is_never_a_response(self):
        for data in (event(choice({'content': 'partial'})), event(choice(finish='stop')),
                     event(choice(finish='stop')) + b'data: [DONE]\n'):
            with self.subTest(data=data):
                parser = ChatStreamParser()
                parser.feed(data)
                self.assertFalse(parser.done)
                with self.assertRaises(StreamProtocolError):
                    parser.response()
        with self.assertRaises(StreamProtocolError):
            ChatStreamParser().feed(DONE)

    def test_rejects_malformed_frames_without_leaking_server_payload(self):
        invalid = (b'data: \xff\n\n', b'data: {\n\n', b'data: []\n\n',
                   b'data: {"choices": [], "choices": []}\n\n',
                   b'data: {"choices": [], "top": NaN}\n\n',
                   event({'error': {'message': 'server-only diagnostic'}}),
                   event({'choices': [{'index': False, 'delta': {}}]}),
                   event({'choices': [{}, {}]}), event({'choices': {}}),
                   event(choice({'content': 5})),
                   event(choice({'reasoning_content': 'one', 'reasoning': 'two'})),
                   event(choice(finish='unknown')), event(choice(finish='function_call')))
        for data in invalid:
            with self.subTest(data=data):
                parser = ChatStreamParser()
                with self.assertRaises(StreamProtocolError) as caught:
                    parser.feed(data)
                self.assertNotIn('server-only diagnostic', str(caught.exception))
                with self.assertRaises(StreamProtocolError):
                    parser.feed(event(choice(finish='stop')) + DONE)

    def test_rejects_inconsistent_model_and_completion_identity(self):
        good = event(choice({'content': 'start'}, model='local-model', id='first'))
        for value in (choice(finish='stop', model='other', id='first'),
                      choice(finish='stop', model='local-model', id='second')):
            with self.subTest(value=value), self.assertRaises(StreamProtocolError):
                ChatStreamParser().feed(good + event(value))
        with self.assertRaises(StreamProtocolError):
            ChatStreamParser(expected_model='local-model').feed(event(choice(finish='stop')) + DONE)

    def test_rejects_extra_choices_after_finish_and_data_after_done(self):
        finished = event(choice(finish='stop'))
        for extra in (event(choice({'content': 'extra'})), event(choice(finish='stop')),
                      DONE + event({'choices': []})):
            with self.subTest(extra=extra), self.assertRaises(StreamProtocolError):
                ChatStreamParser().feed(finished + extra)

    def test_rejects_invalid_tool_shape_or_arguments(self):
        valid = tool(0, call_id='a', name='read', arguments='{}')
        invalid = ([], [tool(1, call_id='a', name='read', arguments='{}')],
                   [tool(0, name='read', arguments='{}')],
                   [tool(0, call_id='a', name='read', arguments='{}', kind='other')],
                   [tool(0, call_id='a', name='read', arguments='[]')],
                   [tool(0, call_id='a', name='read', arguments='{"x":1,"x":2}')],
                   [tool(0, call_id='a', name='read', arguments='{"x":1e9999}')],
                   [tool(0, call_id='a', name='read', arguments=r'{"x":"\ud800"}')],
                   [tool(0, call_id='a', name='read', arguments='{')],
                   [tool(0, call_id='a', name='read file', arguments='{}')],
                   [valid, tool(1, call_id='a', name='read', arguments='{}')])
        for fragments in invalid:
            with self.subTest(fragments=fragments), self.assertRaises(StreamProtocolError):
                ChatStreamParser().feed(event(choice({'tool_calls': fragments}, finish='tool_calls'))
                                        + DONE)
        with self.assertRaises(StreamProtocolError):
            ChatStreamParser().feed(event(choice({'tool_calls': [valid]}, finish='stop')) + DONE)

    def test_stream_line_event_and_tool_limits(self):
        limits_and_data = (
            ({'max_stream_bytes': 5}, b':abc\n\n'),
            ({'max_line_bytes': 5}, b':abcde'),
            ({'max_event_bytes': 5}, b'data: 123\ndata: 456\n'),
            ({'max_tool_calls': 1}, event(choice({'tool_calls': [tool(1)]}))),
        )
        for limits, data in limits_and_data:
            with self.subTest(limits=limits), self.assertRaises(StreamProtocolError):
                ChatStreamParser(**limits).feed(data)
        parser = ChatStreamParser(max_line_bytes=5)
        parser.feed(b':abcd')
        with self.assertRaises(StreamProtocolError):
            parser.feed(b'e')

    def test_usage_preserves_unknown_and_rejects_invalid_or_inconsistent_counts(self):
        parser = ChatStreamParser()
        parser.feed(event(choice(finish='stop'))
                    + event({'choices': [], 'usage': {'completion_tokens': 0}}) + DONE)
        self.assertEqual(parser.response().usage, TokenUsage(completion_tokens=0))
        for usage in ({'completion_tokens': True}, {'prompt_tokens': -1},
                      {'total_tokens': 2**53},
                      {'prompt_tokens': 1, 'prompt_tokens_details': {'cached_tokens': 2}},
                      {'prompt_tokens': 5, 'completion_tokens': 3, 'total_tokens': 9}):
            with self.subTest(usage=usage), self.assertRaises(StreamProtocolError):
                ChatStreamParser().feed(event({'choices': [], 'usage': usage}))
        with self.assertRaises(StreamProtocolError):
            ChatStreamParser().feed(event({'choices': [], 'usage': {'completion_tokens': 1}})
                                    + event({'choices': [], 'usage': {'completion_tokens': 2}}))
