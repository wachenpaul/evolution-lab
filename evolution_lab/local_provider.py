"""Trusted loopback transport for one bounded chat request.

A local caller owns experiment admission and token reservations. Server output
is returned as typed data for independent validation and is never executed here.
"""

from __future__ import annotations

import errno
import http.client
import io
import ipaddress
import json
import math
import select
import socket
import threading
import time
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlsplit

from .provider_protocol import (
    MAX_TOOL_CALLS,
    TOOL_NAME,
    ChatResponse,
    ChatStreamParser,
    StreamProtocolError,
    TokenUsage,
    ToolCall,
)


MAX_REQUEST_BYTES = None  # optional cap; None means unlimited
MAX_MESSAGES = None  # optional cap; None means unlimited
MAX_COMPLETION_TOKENS = 64 * 1024
MAX_TOOLS = None  # optional cap on offered tools; agents build their own
CHAT_ROUTE = '/v1/chat/completions'
REASONING_EFFORTS = frozenset({'none', 'low', 'medium', 'high', 'xhigh'})
CANCELLATION_INTERVAL = .025
CONNECT_PENDING = {errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, errno.EINTR}
if hasattr(errno, 'WSAEWOULDBLOCK'):
    CONNECT_PENDING.add(errno.WSAEWOULDBLOCK)


class MessageRole(str, Enum):
    SYSTEM = 'system'
    USER = 'user'
    ASSISTANT = 'assistant'
    TOOL = 'tool'


class ReasoningField(str, Enum):
    TOP_LEVEL = 'reasoning_effort'
    CHAT_TEMPLATE = 'chat_template_kwargs'


class ProviderStatus(str, Enum):
    COMPLETED = 'completed'
    CANCELLED = 'cancelled'
    DEADLINE_EXCEEDED = 'deadline_exceeded'
    CONNECTION_ERROR = 'connection_error'
    HTTP_ERROR = 'http_error'
    PROTOCOL_ERROR = 'protocol_error'
    COMPLETION_LIMIT_EXCEEDED = 'completion_limit_exceeded'


@dataclass(frozen=True)
class ChatMessage:
    role: MessageRole
    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None


@dataclass(frozen=True)
class FunctionTool:
    name: str
    description: str
    parameters: dict[str, object]


@dataclass(frozen=True)
class ChatRequest:
    model: str
    messages: tuple[ChatMessage, ...]
    max_completion_tokens: int
    tools: tuple[FunctionTool, ...] = ()
    reasoning_effort: str | None = None
    seed: int | None = None
    temperature: float | None = None


@dataclass(frozen=True)
class InferenceResult:
    status: ProviderStatus
    attempts: int
    response: ChatResponse | None = None
    http_status: int | None = None
    overrun_usage: TokenUsage | None = None


@dataclass(frozen=True)
class _LoopbackEndpoint:
    address: ipaddress.IPv4Address | ipaddress.IPv6Address
    port: int

    @classmethod
    def parse(cls, url):
        invalid = 'configure an explicit numeric loopback HTTP endpoint on /v1'
        if (not isinstance(url, str) or len(url) > 256 or not url.isascii()
                or any(not 33 <= ord(char) <= 126 for char in url) or any(char in url for char in '?#%')):
            raise ValueError(invalid)
        try:
            parsed = urlsplit(url)
            address = ipaddress.ip_address(parsed.hostname or '')
            port = parsed.port
        except ValueError:
            raise ValueError(invalid) from None
        host = f'[{parsed.hostname}]' if address.version == 6 else parsed.hostname
        if (parsed.scheme != 'http' or not address.is_loopback or not port
                or parsed.netloc != f'{host}:{port}' or parsed.path not in ('/v1', '/v1/')):
            raise ValueError(invalid)
        return cls(address, port)


class _Interrupted(Exception):
    def __init__(self, status):
        self.status = status


@dataclass(frozen=True)
class _Budget:
    deadline: float
    cancellation: threading.Event | None

    def remaining(self):
        if self.cancellation is not None and self.cancellation.is_set():
            raise _Interrupted(ProviderStatus.CANCELLED)
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise _Interrupted(ProviderStatus.DEADLINE_EXCEEDED)
        return remaining

    def wait_for_socket(self, sock, *, write=False):
        readers, writers = ([], [sock]) if write else ([sock], [])
        while True:
            delay = self.remaining()
            if self.cancellation is not None:
                delay = min(delay, CANCELLATION_INTERVAL)
            ready = select.select(readers, writers, [sock], delay)
            self.remaining()
            if any(ready):
                return

    def wait_for_retry(self, delay):
        delay = min(delay, self.remaining())
        if self.cancellation is None:
            time.sleep(delay)
        else:
            self.cancellation.wait(delay)
        self.remaining()


class _SocketReader(io.RawIOBase):
    def __init__(self, sock, budget):
        self._sock = sock
        self._budget = budget

    def readable(self):
        return True

    def readinto(self, buffer):
        while True:
            self._budget.remaining()
            try:
                size = self._sock.recv_into(buffer)
            except BlockingIOError:
                self._budget.wait_for_socket(self._sock)
            else:
                self._budget.remaining()
                return size

    def close(self):
        try:
            self._sock.close()
        finally:
            super().close()


class _BudgetedSocket:
    """The socket interface HTTPConnection and HTTPResponse consume."""

    def __init__(self, endpoint, budget):
        self._budget = budget
        budget.remaining()
        ipv6 = endpoint.address.version == 6
        self._sock = socket.socket(socket.AF_INET6 if ipv6 else socket.AF_INET, socket.SOCK_STREAM)
        address = (str(endpoint.address), endpoint.port)
        try:
            self._sock.setblocking(False)
            error = self._sock.connect_ex((*address, 0, 0) if ipv6 else address)
            if error in CONNECT_PENDING:
                budget.wait_for_socket(self._sock, write=True)
                error = self._sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if error:
                raise OSError(error, 'loopback connection failed')
            budget.remaining()
        except BaseException:
            self._sock.close()
            raise

    def sendall(self, data):
        pending = memoryview(data)
        while pending:
            self._budget.remaining()
            try:
                sent = self._sock.send(pending)
            except BlockingIOError:
                self._budget.wait_for_socket(self._sock, write=True)
                continue
            if not sent:
                raise ConnectionError('loopback socket closed during write')
            pending = pending[sent:]
        self._budget.remaining()

    def makefile(self, mode):
        if mode != 'rb':
            raise ValueError('response stream must be binary')
        # HTTPConnection may close its handle before returning a response whose
        # headers specify Connection: close. The response owns a separate handle.
        sock = self._sock.dup()
        try:
            sock.setblocking(False)
            return io.BufferedReader(_SocketReader(sock, self._budget))
        except BaseException:
            sock.close()
            raise

    def close(self):
        self._sock.close()


class _LoopbackConnection(http.client.HTTPConnection):
    def __init__(self, endpoint, budget):
        super().__init__(str(endpoint.address), endpoint.port)
        self._endpoint = endpoint
        self._budget = budget

    def connect(self):
        self.sock = _BudgetedSocket(self._endpoint, self._budget)


def _bounded_text(value, limit, label, *, allow_empty=False):
    if (not isinstance(value, str) or (limit is not None and len(value) > limit)
            or (not allow_empty and not value.strip())):
        raise ValueError(f'invalid {label}')
    return value


def _tool_name(name):
    if not isinstance(name, str) or TOOL_NAME.fullmatch(name) is None:
        raise ValueError('invalid function tool name')
    return name


def _message_payload(message, budget):
    budget.remaining()
    if not isinstance(message, ChatMessage) or not isinstance(message.role, MessageRole):
        raise ValueError('invalid chat message')
    if not isinstance(message.tool_calls, tuple) or len(message.tool_calls) > MAX_TOOL_CALLS:
        raise ValueError('invalid chat message tool calls')
    payload = {'role': message.role.value, 'content': message.content}
    if message.tool_calls:
        if message.role is not MessageRole.ASSISTANT:
            raise ValueError('tool calls require an assistant message')
        calls = []
        for call in message.tool_calls:
            budget.remaining()
            if not isinstance(call, ToolCall):
                raise ValueError('invalid previous tool call')
            call_id = _bounded_text(call.id, 256, 'tool call identity')
            arguments = _bounded_text(call.arguments, MAX_REQUEST_BYTES, 'tool arguments')
            call.decode_arguments()
            calls.append({'id': call_id, 'type': 'function',
                          'function': {'name': _tool_name(call.name), 'arguments': arguments}})
        payload['tool_calls'] = calls
    if message.content is not None or not message.tool_calls:
        _bounded_text(message.content, MAX_REQUEST_BYTES, 'chat message content', allow_empty=True)
    if message.role is MessageRole.TOOL:
        payload['tool_call_id'] = _bounded_text(message.tool_call_id, 256, 'tool call identity')
    elif message.tool_call_id is not None:
        raise ValueError('tool call identity requires a tool message')
    return payload


def _tool_payload(tool):
    if not isinstance(tool, FunctionTool) or not isinstance(tool.parameters, dict):
        raise ValueError('invalid function tool')
    return {'type': 'function', 'function': {'name': _tool_name(tool.name),
            'description': _bounded_text(tool.description, 4096, 'tool description', allow_empty=True),
            'parameters': tool.parameters}}


def _request_body(request, reasoning_field, budget):
    if not isinstance(request, ChatRequest):
        raise ValueError('invalid chat request')
    _bounded_text(request.model, 256, 'model identity')
    if not isinstance(request.messages, tuple) or not request.messages or (
            MAX_MESSAGES is not None and len(request.messages) > MAX_MESSAGES):
        raise ValueError('invalid chat messages')
    if type(request.max_completion_tokens) is not int or not 1 <= request.max_completion_tokens <= MAX_COMPLETION_TOKENS:
        raise ValueError('invalid completion token limit')
    if not isinstance(request.tools, tuple) or (MAX_TOOLS is not None and len(request.tools) > MAX_TOOLS):
        raise ValueError('invalid function tool list')
    payload = {'model': request.model, 'messages': [_message_payload(item, budget) for item in request.messages],
               'max_tokens': request.max_completion_tokens, 'stream': True,
               'stream_options': {'include_usage': True}}
    if request.seed is not None:
        if type(request.seed) is not int or not -(2**31) <= request.seed < 2**31:
            raise ValueError('invalid sampling seed')
        payload['seed'] = request.seed
    if request.temperature is not None:
        payload['temperature'] = _bounded_number(request.temperature, 0, 2, 'temperature')
    if request.tools:
        tools = [_tool_payload(tool) for tool in request.tools]
        if len({tool.name for tool in request.tools}) != len(tools):
            raise ValueError('duplicate function tool name')
        payload['tools'] = tools
    if request.reasoning_effort is not None:
        if (reasoning_field is None or not isinstance(request.reasoning_effort, str)
                or request.reasoning_effort not in REASONING_EFFORTS):
            raise ValueError('reasoning effort requires explicit supported provider configuration')
        if reasoning_field is ReasoningField.CHAT_TEMPLATE:
            payload[reasoning_field.value] = {'reasoning_effort': request.reasoning_effort}
        else:
            payload[reasoning_field.value] = request.reasoning_effort
    body = bytearray()
    try:
        encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        for part in encoder.iterencode(payload):
            budget.remaining()
            raw = part.encode('utf-8')
            if MAX_REQUEST_BYTES is not None and len(body) + len(raw) > MAX_REQUEST_BYTES:
                raise ValueError('chat request exceeds byte limit')
            body.extend(raw)
    except (TypeError, RecursionError, UnicodeEncodeError):
        raise ValueError('invalid chat request JSON') from None
    return bytes(body)


def _bounded_number(value, minimum, maximum, label):
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise ValueError(f'invalid {label}')
    return value


class LocalProvider:
    """Bounded HTTP/SSE for explicitly configured local model servers."""

    def __init__(self, base_url: str, *, timeout: float = 60, max_attempts: int = 2,
                 retry_delay: float = .05, api_key: str | None = None,
                 reasoning_field: ReasoningField | None = None):
        self._endpoint = _LoopbackEndpoint.parse(base_url)
        self._timeout = _bounded_number(timeout, .001, 600, 'timeout')
        self._retry_delay = _bounded_number(retry_delay, 0, 1, 'retry delay')
        if type(max_attempts) is not int or not 1 <= max_attempts <= 3:
            raise ValueError('invalid attempt limit')
        if api_key is not None and (not isinstance(api_key, str) or not 1 <= len(api_key) <= 4096
                                    or any(not 33 <= ord(char) <= 126 for char in api_key)):
            raise ValueError('invalid local authorization token')
        if reasoning_field is not None and not isinstance(reasoning_field, ReasoningField):
            raise ValueError('invalid provider reasoning field')
        self._max_attempts = max_attempts
        self._api_key = api_key
        self._reasoning_field = reasoning_field

    def complete(self, request: ChatRequest, *, deadline: float | None = None,
                 cancellation: threading.Event | None = None) -> InferenceResult:
        """Use one absolute monotonic deadline across encoding, I/O and retries."""
        expires = time.monotonic() + self._timeout
        if deadline is not None:
            if type(deadline) not in (int, float):
                raise ValueError('invalid monotonic deadline')
            try:
                caller_deadline = float(deadline)
            except OverflowError:
                raise ValueError('invalid monotonic deadline') from None
            if not math.isfinite(caller_deadline):
                raise ValueError('invalid monotonic deadline')
            expires = min(expires, caller_deadline)
        if cancellation is not None and not isinstance(cancellation, threading.Event):
            raise ValueError('invalid cancellation event')
        budget = _Budget(expires, cancellation)
        attempts = 0
        try:
            budget.remaining()
            body = _request_body(request, self._reasoning_field, budget)
            for attempt in range(1, self._max_attempts + 1):
                budget.remaining()
                attempts = attempt
                result, retryable = self._attempt(request, body, budget, attempt)
                budget.remaining()
                if not retryable or attempt == self._max_attempts:
                    return result
                budget.wait_for_retry(self._retry_delay)
        except _Interrupted as exc:
            return InferenceResult(exc.status, attempts)
        raise AssertionError('attempt loop did not produce an outcome')

    def _attempt(self, request, body, budget, attempt):
        connection = _LoopbackConnection(self._endpoint, budget)
        try:
            try:
                connection.connect()
            except OSError:
                return InferenceResult(ProviderStatus.CONNECTION_ERROR, attempt), True
            headers = {'Accept': 'text/event-stream', 'Content-Type': 'application/json', 'Connection': 'close'}
            if self._api_key is not None:
                headers['Authorization'] = f'Bearer {self._api_key}'
            connection.request('POST', CHAT_ROUTE, body, headers)
            with connection.getresponse() as response:
                if response.status != 200:
                    failure = InferenceResult(ProviderStatus.HTTP_ERROR, attempt, http_status=response.status)
                    return failure, response.status == 429
                if response.headers.get_content_type() != 'text/event-stream':
                    return InferenceResult(ProviderStatus.PROTOCOL_ERROR, attempt), False
                parser = ChatStreamParser(expected_model=request.model)
                while not parser.done:
                    budget.remaining()
                    chunk = response.read1(64 * 1024)
                    if not chunk:
                        break
                    parser.feed(chunk)
                result = parser.response()
            if result.usage is not None and result.usage.completion_tokens is not None:
                if result.usage.completion_tokens > request.max_completion_tokens:
                    return InferenceResult(ProviderStatus.COMPLETION_LIMIT_EXCEEDED, attempt,
                                           overrun_usage=result.usage), False
            permitted_tools = {tool.name for tool in request.tools}
            if any(call.name not in permitted_tools for call in result.tool_calls):
                return InferenceResult(ProviderStatus.PROTOCOL_ERROR, attempt), False
            return InferenceResult(ProviderStatus.COMPLETED, attempt, response=result), False
        except OSError:
            # The request may already have reached the server. Retrying could
            # duplicate inference and consume a second unreserved budget.
            return InferenceResult(ProviderStatus.CONNECTION_ERROR, attempt), False
        except (http.client.HTTPException, StreamProtocolError):
            return InferenceResult(ProviderStatus.PROTOCOL_ERROR, attempt), False
        finally:
            connection.close()
