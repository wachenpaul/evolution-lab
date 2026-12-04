"""Pure decoder for a bounded, single-choice OpenAI-compatible chat stream.

The trusted transport owns endpoint validation, timeouts, cancellation and retry.
Decoded responses are data. The caller must independently authorize tool calls
and validate arguments against its tool contracts before using them.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from enum import Enum


MAX_STREAM_BYTES = 16 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024
MAX_EVENT_BYTES = 1024 * 1024
MAX_TOOL_CALLS = 16
MAX_TOKEN_COUNT = 2**53 - 1
LINE_ENDING = re.compile(rb'\r\n?|\n')
TOOL_NAME = re.compile(r'[A-Za-z0-9_-]{1,64}')


class StreamProtocolError(ValueError):
    """The provider response was invalid, truncated or exceeded a bound."""


class FinishReason(str, Enum):
    STOP = 'stop'
    TOOL_CALLS = 'tool_calls'
    LENGTH = 'length'
    CONTENT_FILTER = 'content_filter'


@dataclass(frozen=True)
class TokenUsage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cached_prompt_tokens: int | None = None


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str

    def decode_arguments(self) -> dict:
        value = _json_object(self.arguments, 'invalid tool arguments')
        try:
            # Validate Unicode strings inside the nested argument object.
            json.dumps(value, ensure_ascii=False).encode('utf-8')
        except (UnicodeEncodeError, RecursionError):
            raise StreamProtocolError('invalid tool arguments') from None
        return value


@dataclass(frozen=True)
class ChatResponse:
    content: str
    reasoning: str
    refusal: str
    tool_calls: tuple[ToolCall, ...]
    finish_reason: FinishReason
    usage: TokenUsage | None
    model: str | None
    completion_id: str | None


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def _finite_number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('nonfinite JSON number')
    return number


def _json_object(raw: bytes | str, error: str) -> dict:
    try:
        if isinstance(raw, bytes):
            raw = raw.decode('utf-8')
        result = json.loads(raw, object_pairs_hook=_unique_pairs,
                            parse_float=_finite_number, parse_constant=_finite_number)
        if not isinstance(result, dict):
            raise ValueError('expected JSON object')
    except (ValueError, RecursionError, OverflowError):
        raise StreamProtocolError(error) from None
    return result


def _text(obj, key):
    value = obj.get(key)
    if value is None:
        return ''
    if not isinstance(value, str):
        raise StreamProtocolError('invalid text field')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        raise StreamProtocolError('invalid Unicode text') from None
    return value


def _object(obj, key):
    value = obj.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise StreamProtocolError('invalid object field')
    return value


def _token_count(obj, key):
    value = obj.get(key)
    if value is not None and (type(value) is not int or not 0 <= value <= MAX_TOKEN_COUNT):
        raise StreamProtocolError('invalid provider token count')
    return value


def _usage(obj):
    prompt = _token_count(obj, 'prompt_tokens')
    completion = _token_count(obj, 'completion_tokens')
    total = _token_count(obj, 'total_tokens')
    cached = _token_count(_object(obj, 'prompt_tokens_details'), 'cached_tokens')
    if prompt is not None and cached is not None and cached > prompt:
        raise StreamProtocolError('cached token count exceeds prompt count')
    if (prompt is not None and completion is not None and total is not None
            and total != prompt + completion):
        raise StreamProtocolError('inconsistent total token count')
    return TokenUsage(prompt, completion, total, cached)


@dataclass
class _ToolFragments:
    ids: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    arguments: list[str] = field(default_factory=list)

    def extend(self, part):
        if part.get('type') not in (None, 'function'):
            raise StreamProtocolError('unsupported tool call type')
        function = _object(part, 'function')
        self.ids.append(_text(part, 'id'))
        self.names.append(_text(function, 'name'))
        self.arguments.append(_text(function, 'arguments'))

    def complete(self):
        call = ToolCall(''.join(self.ids), ''.join(self.names), ''.join(self.arguments))
        if not call.id.strip() or TOOL_NAME.fullmatch(call.name) is None:
            raise StreamProtocolError('invalid tool call identity')
        # Reject malformed and ambiguous JSON before publishing a completed call.
        call.decode_arguments()
        return call


class ChatStreamParser:
    """Decode one SSE response from byte chunks, without opening a connection.

    Feed data in transport order. A successful response requires a supported
    terminal reason and a dispatched [DONE] event. A parser that has rejected
    data cannot be reused. Limit overrides may only tighten the fixed ceilings.
    """

    def __init__(self, *, expected_model: str | None = None,
                 max_stream_bytes: int = MAX_STREAM_BYTES, max_line_bytes: int = MAX_LINE_BYTES,
                 max_event_bytes: int = MAX_EVENT_BYTES, max_tool_calls: int = MAX_TOOL_CALLS):
        for value, maximum in ((max_stream_bytes, MAX_STREAM_BYTES), (max_line_bytes, MAX_LINE_BYTES),
                               (max_event_bytes, MAX_EVENT_BYTES), (max_tool_calls, MAX_TOOL_CALLS)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError('invalid stream limit')
        if expected_model is not None and (not isinstance(expected_model, str)
                                           or not expected_model.strip()):
            raise ValueError('invalid expected model')
        self._expected_model = expected_model
        self._max_stream_bytes = max_stream_bytes
        self._max_line_bytes = max_line_bytes
        self._max_event_bytes = max_event_bytes
        self._max_tool_calls = max_tool_calls
        self._received = 0
        self._line = bytearray()
        self._first_line = True
        self._ends_with_cr = False
        self._event = bytearray()
        self._content: list[str] = []
        self._reasoning: list[str] = []
        self._refusal: list[str] = []
        self._tools: dict[int, _ToolFragments] = {}
        self._finish: FinishReason | None = None
        self._usage: TokenUsage | None = None
        self._model: str | None = None
        self._completion_id: str | None = None
        self._response: ChatResponse | None = None
        self._failed = False

    @property
    def done(self) -> bool:
        return self._response is not None and not self._failed

    def response(self) -> ChatResponse:
        if not self.done:
            raise StreamProtocolError('incomplete or invalid provider stream')
        assert self._response is not None
        return self._response

    def feed(self, chunk: bytes) -> bool:
        """Return whether the chunk produced any output fragments."""
        if self._failed:
            raise StreamProtocolError('provider stream already rejected')
        if not isinstance(chunk, bytes):
            raise TypeError('provider stream requires bytes')
        if not chunk:
            return False
        try:
            self._received += len(chunk)
            if self._received > self._max_stream_bytes:
                raise StreamProtocolError('provider stream exceeds byte limit')
            return self._feed_chunk(chunk)
        except StreamProtocolError:
            self._failed = True
            raise

    def _feed_chunk(self, chunk):
        # The CR already terminated its line, so skip its LF when split across reads.
        start = int(self._ends_with_cr and chunk.startswith(b'\n'))
        self._ends_with_cr = chunk.endswith(b'\r')
        had_output = False
        for ending in LINE_ENDING.finditer(chunk, start):
            self._extend_line(chunk, start, ending.start())
            had_output = self._consume_line(bytes(self._line)) or had_output
            self._line.clear()
            start = ending.end()
        self._extend_line(chunk, start, len(chunk))
        return had_output

    def _extend_line(self, chunk, start, end):
        if len(self._line) + end - start > self._max_line_bytes:
            raise StreamProtocolError('provider SSE line exceeds byte limit')
        self._line.extend(chunk[start:end])

    def _consume_line(self, line):
        if self._first_line:
            self._first_line = False
            line = line.removeprefix(b'\xef\xbb\xbf')
        if not line and self._event:
            data = bytes(self._event[:-1])
            self._event.clear()
            if data == b'[DONE]':
                self._complete()
                return False
            return self._consume_event(_json_object(data, 'invalid provider event JSON'))
        field_name, _, value = line.partition(b':')
        if field_name != b'data':
            return False
        if self.done:
            raise StreamProtocolError('provider sent data after stream completion')
        value = value.removeprefix(b' ')
        if len(self._event) + len(value) + 1 > self._max_event_bytes:
            raise StreamProtocolError('provider SSE event exceeds byte limit')
        self._event.extend(value)
        self._event.append(10)
        return False

    def _consume_event(self, message):
        if message.get('error') is not None:
            raise StreamProtocolError('provider reported an error')
        self._model = self._stable_value(message, 'model', self._model, self._expected_model)
        self._completion_id = self._stable_value(message, 'id', self._completion_id)
        if message.get('usage') is not None:
            usage = _usage(_object(message, 'usage'))
            if self._usage is not None and usage != self._usage:
                raise StreamProtocolError('inconsistent provider usage')
            self._usage = usage
        choices = message.get('choices')
        if not isinstance(choices, list) or len(choices) > 1:
            raise StreamProtocolError('expected at most one chat choice per event')
        if not choices:
            return False
        choice = choices[0]
        index = choice.get('index', 0) if isinstance(choice, dict) else None
        if type(index) is not int or index != 0:
            raise StreamProtocolError('invalid chat choice index')
        if self._finish is not None:
            raise StreamProtocolError('provider sent a choice after its terminal reason')
        had_output = self._consume_delta(_object(choice, 'delta'))
        if choice.get('finish_reason') is not None:
            try:
                self._finish = FinishReason(choice['finish_reason'])
            except ValueError:
                raise StreamProtocolError('unsupported provider finish reason') from None
        return had_output

    @staticmethod
    def _stable_value(message, key, previous, expected=None):
        if message.get(key) is None:
            return previous
        value = _text(message, key)
        if (not value.strip() or (previous is not None and previous != value)
                or (expected is not None and expected != value)):
            raise StreamProtocolError('inconsistent provider response identity')
        return value

    def _consume_delta(self, delta):
        if delta.get('role') not in (None, 'assistant') or delta.get('function_call') is not None:
            raise StreamProtocolError('unsupported chat delta')
        content = _text(delta, 'content')
        reasoning = _text(delta, 'reasoning_content')
        alias = _text(delta, 'reasoning')
        refusal = _text(delta, 'refusal')
        if reasoning and alias and reasoning != alias:
            raise StreamProtocolError('conflicting reasoning fields')
        if content:
            self._content.append(content)
        if reasoning or alias:
            self._reasoning.append(reasoning or alias)
        if refusal:
            self._refusal.append(refusal)
        parts = delta.get('tool_calls')
        if parts is not None:
            self._consume_tool_fragments(parts)
        return bool(content or reasoning or alias or refusal or parts)

    def _consume_tool_fragments(self, parts):
        if not isinstance(parts, list) or len(parts) > self._max_tool_calls:
            raise StreamProtocolError('invalid tool fragment list')
        seen = set()
        for part in parts:
            index = part.get('index') if isinstance(part, dict) else None
            if type(index) is not int or not 0 <= index < self._max_tool_calls or index in seen:
                raise StreamProtocolError('invalid tool fragment index')
            seen.add(index)
            self._tools.setdefault(index, _ToolFragments()).extend(part)

    def _complete(self):
        if self._finish is None or (self._expected_model is not None and self._model is None):
            raise StreamProtocolError('provider stream ended without required response metadata')
        calls = ()
        if self._finish == FinishReason.TOOL_CALLS:
            indexes = range(len(self._tools))
            if not self._tools or list(indexes) != sorted(self._tools):
                raise StreamProtocolError('missing or noncontiguous completed tool calls')
            calls = tuple(self._tools[index].complete() for index in indexes)
            if len({call.id for call in calls}) != len(calls):
                raise StreamProtocolError('duplicate completed tool call identity')
        elif self._finish == FinishReason.STOP and self._tools:
            raise StreamProtocolError('stop finish cannot contain tool call fragments')
        self._response = ChatResponse(''.join(self._content), ''.join(self._reasoning),
                                      ''.join(self._refusal), calls, self._finish, self._usage,
                                      self._model, self._completion_id)
