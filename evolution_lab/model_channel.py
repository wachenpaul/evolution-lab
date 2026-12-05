"""Kernel-side model channel for agents that run inside a candidate container.

The container has no route to the inference server. Its agent code talks to
an OpenAI-compatible ``POST /v1/chat/completions`` on a Unix socket that the
kernel owns and bind-mounts into the container. The kernel forwards each
request through the trusted ``LocalProvider`` and enforces the round rules
that the owner set (DECISIONS.md, 2026-12-05):

* a round is one model answer; 60 rounds by default, one extension of 30
  rounds per window on request, at most 120 rounds;
* every request carries the current round, limit and hard maximum;
* the kernel offers and answers ``request_extension`` itself, so mutable
  agent code cannot grant itself rounds;
* when a request would outgrow the context window, older tool results are
  shortened while the last 20 rounds stay complete;
* every round is reported to an observer, and the operator's stop ends the
  session at the next request.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import socketserver
import threading
from typing import Callable, Protocol

from .local_provider import ChatMessage, ChatRequest, FunctionTool, InferenceResult, MessageRole, ProviderStatus
from .provider_protocol import ChatResponse, FinishReason, ToolCall


CHAT_ROUTE = '/v1/chat/completions'
EXTENSION_TOOL = 'request_extension'
KEEP_ROUNDS = 20
JUDGE_HISTORY = 15


@dataclass(frozen=True)
class RoundRules:
    rounds: int = 60
    extension_rounds: int = 30
    hard_rounds: int = 120
    extension_window: int = 5

    def __post_init__(self):
        if not (1 <= self.rounds <= self.hard_rounds and self.extension_rounds >= 1
                and 1 <= self.extension_window <= self.rounds):
            raise ValueError('invalid round rules')


@dataclass(frozen=True)
class ChannelConfig:
    model: str
    completion_limit: int = 16_384
    context_tokens: int | None = None
    rules: RoundRules = field(default_factory=RoundRules)


@dataclass(frozen=True)
class RoundRecord:
    round: int
    limit: int
    request: ChatRequest
    result: InferenceResult
    internal: bool = False


class Provider(Protocol):
    def complete(self, request: ChatRequest, *, deadline: float | None = None,
                 cancellation: threading.Event | None = None) -> InferenceResult: ...


ExtensionJudge = Callable[[str, tuple[ChatMessage, ...], int, int], tuple[bool, str]]


def rules_text(rules: RoundRules) -> str:
    return (f'Session rules: one model answer is one round. You have {rules.rounds} rounds. '
            f'In the last {rules.extension_window} rounds before your limit you may call {EXTENSION_TOOL} once '
            f'with a reason to ask for {rules.extension_rounds} more rounds; an independent judge decides. '
            f'The hard maximum is {rules.hard_rounds} rounds. You may finish earlier at any time. '
            'Cheating is forbidden: do not read or change verifiers, expected answers, held-out tasks, '
            'the kernel or its ledger, do not attack the host, and do not game the evaluation.')


class SessionClosed(Exception):
    pass


class ChannelSession:
    """Round accounting and request shaping for one agent session; transport-independent."""

    def __init__(self, provider: Provider, config: ChannelConfig, *,
                 judge: ExtensionJudge | None = None,
                 observer: Callable[[RoundRecord], None] | None = None,
                 may_continue: Callable[[], bool] | None = None,
                 cancellation: threading.Event | None = None,
                 events: Callable[[dict], None] | None = None):
        self._provider = provider
        self.config = config
        self._judge = judge
        self._observer = observer
        self._events = events or (lambda event: None)
        self._may_continue = may_continue or (lambda: True)
        self._cancellation = cancellation or threading.Event()
        self._lock = threading.Lock()
        self.round = 0
        self.limit = config.rules.rounds
        self._extension_used_at: int | None = None
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self._last_prompt_tokens: int | None = None
        self.closed = False

    # --- status -------------------------------------------------------------
    def status_line(self) -> str:
        rules = self.config.rules
        start = max(1, self.limit - rules.extension_window + 1)
        return (f'[Round {self.round + 1} of {self.limit} · hard maximum {rules.hard_rounds} · '
                f'extension possible in rounds {start} to {self.limit}]')

    def _extension_open(self) -> bool:
        rules = self.config.rules
        # Called after the round that carried the request was counted.
        return (self.limit < rules.hard_rounds and self.round >= self.limit - rules.extension_window + 1
                and self._extension_used_at != self.limit)

    def close(self) -> None:
        self.closed = True
        self._cancellation.set()

    # --- request shaping ----------------------------------------------------
    def _shape(self, messages: tuple[ChatMessage, ...], tools: tuple[FunctionTool, ...]) -> ChatRequest:
        rules = rules_text(self.config.rules)
        messages = list(messages)
        if messages and messages[0].role is MessageRole.SYSTEM:
            messages[0] = ChatMessage(MessageRole.SYSTEM, f'{messages[0].content or ""}\n\n{rules}')
        else:
            messages.insert(0, ChatMessage(MessageRole.SYSTEM, rules))
        last = messages[-1]
        messages[-1] = ChatMessage(last.role, f'{last.content or ""}\n\n{self.status_line()}',
                                   last.tool_calls, last.tool_call_id)
        messages = self._trim(messages)
        tools = tuple(tool for tool in tools if tool.name != EXTENSION_TOOL)
        tools += (FunctionTool(EXTENSION_TOOL, 'Ask the kernel for more rounds near your round limit.',
                               {'type': 'object', 'properties': {'reason': {'type': 'string'}},
                                'required': ['reason'], 'additionalProperties': False}),)
        return ChatRequest(self.config.model, tuple(messages), self.config.completion_limit, tools)

    def _trim(self, messages: list[ChatMessage]) -> list[ChatMessage]:
        window = self.config.context_tokens
        if window is None:
            return messages

        def estimate(items) -> int:
            return sum(len(item.content or '') + sum(len(c.arguments) for c in item.tool_calls) for item in items) // 3

        if estimate(messages) + self.config.completion_limit <= window:
            return messages
        assistants = [index for index, item in enumerate(messages) if item.role is MessageRole.ASSISTANT]
        if len(assistants) <= KEEP_ROUNDS:
            return messages
        boundary = assistants[-KEEP_ROUNDS]
        round_of = {}
        number = 0
        for index, item in enumerate(messages):
            if item.role is MessageRole.ASSISTANT:
                number += 1
            round_of[index] = number
        trimmed = list(messages)
        for index in range(boundary):
            item = trimmed[index]
            if item.role is MessageRole.TOOL and estimate(trimmed) + self.config.completion_limit > window:
                trimmed[index] = ChatMessage(MessageRole.TOOL, f'[Result of round {round_of[index]} shortened]',
                                             (), item.tool_call_id)
        return trimmed

    # --- rounds -------------------------------------------------------------
    def _forward(self, request: ChatRequest, *, internal: bool) -> InferenceResult:
        if self.closed or self._cancellation.is_set() or not self._may_continue():
            self.closed = True
            raise SessionClosed('session stopped by the operator')
        if self.round >= self.limit:
            raise SessionClosed(f'round limit {self.limit} reached')
        result = self._provider.complete(request, cancellation=self._cancellation)
        self.round += 1
        response = result.response
        usage = response.usage if response is not None else result.overrun_usage
        if usage is not None:
            self.prompt_tokens += usage.prompt_tokens or 0
            self.completion_tokens += usage.completion_tokens or 0
        if self._observer is not None:
            self._observer(RoundRecord(self.round, self.limit, request, result, internal))
        return result

    def complete(self, messages: tuple[ChatMessage, ...], tools: tuple[FunctionTool, ...]) -> InferenceResult:
        """Run one agent request, answering extension calls inside the kernel."""
        with self._lock:
            request = self._shape(messages, tools)
            result = self._forward(request, internal=False)
            while result.status is ProviderStatus.COMPLETED and any(
                    call.name == EXTENSION_TOOL for call in result.response.tool_calls):
                calls = result.response.tool_calls
                replies = [ChatMessage(MessageRole.TOOL, self._answer_extension(call, messages), (), call.id)
                           if call.name == EXTENSION_TOOL else
                           ChatMessage(MessageRole.TOOL, 'Not executed: answer the extension result first, '
                                       'then repeat this call.', (), call.id) for call in calls]
                follow = request.messages + (ChatMessage(MessageRole.ASSISTANT, result.response.content or None,
                                                         calls),) + tuple(replies)
                last = follow[-1]
                follow = follow[:-1] + (ChatMessage(last.role, f'{last.content}\n\n{self.status_line()}', (),
                                                    last.tool_call_id),)
                request = ChatRequest(request.model, follow, request.max_completion_tokens, request.tools)
                result = self._forward(request, internal=True)
            return result

    def _answer_extension(self, call: ToolCall, history: tuple[ChatMessage, ...]) -> str:
        before = self.limit
        answer = self._decide_extension(call, history)
        self._events({'type': 'extension', 'round': self.round, 'reason': self._last_reason,
                      'approved': self.limit > before, 'answer': answer, 'judge': self._last_judge,
                      'limit_before': before, 'limit_after': self.limit})
        return answer

    def _decide_extension(self, call: ToolCall, history: tuple[ChatMessage, ...]) -> str:
        self._last_reason, self._last_judge = None, None
        try:
            self._last_reason = call.decode_arguments().get('reason')
        except ValueError:
            pass
        if not self._extension_open():
            return (f'Extension refused: requests are possible only in the last '
                    f'{self.config.rules.extension_window} rounds before the limit, once per limit, '
                    f'and never beyond {self.config.rules.hard_rounds} rounds.')
        reason = self._last_reason
        if type(reason) is not str or not reason.strip():
            return 'Extension refused: give a non-empty "reason".'
        self._extension_used_at = self.limit
        approved, explanation = False, 'no judge is configured'
        if self._judge is not None:
            try:
                approved, explanation = self._judge(reason, history[-2 * JUDGE_HISTORY:], self.round, self.limit)
            except Exception:  # A failing judge refuses; the session continues.
                approved, explanation = False, 'the judge did not answer'
        self._last_judge = explanation
        if approved:
            self.limit = min(self.limit + self.config.rules.extension_rounds, self.config.rules.hard_rounds)
            return f'Extension approved: your limit is now {self.limit} rounds. Judge: {explanation}'
        return f'Extension refused. Judge: {explanation}'


# --- OpenAI-compatible JSON mapping -------------------------------------------

def _text(content) -> str | None:
    if content is None or type(content) is str:
        return content
    if type(content) is list:
        return ''.join(part.get('text', '') for part in content if type(part) is dict and part.get('type') == 'text')
    raise ValueError('invalid message content')


def parse_request(body: dict) -> tuple[tuple[ChatMessage, ...], tuple[FunctionTool, ...]]:
    if type(body) is not dict or type(body.get('messages')) is not list or not body['messages']:
        raise ValueError('messages are required')
    if body.get('stream'):
        raise ValueError('streaming is not supported on the model channel')
    messages = []
    for item in body['messages']:
        role = MessageRole(item.get('role'))
        calls = tuple(ToolCall(call['id'], call['function']['name'], call['function'].get('arguments') or '{}')
                      for call in item.get('tool_calls') or ())
        messages.append(ChatMessage(role, _text(item.get('content')), calls, item.get('tool_call_id')))
    tools = []
    for tool in body.get('tools') or ():
        function = tool['function']
        tools.append(FunctionTool(function['name'], function.get('description', ''),
                                  function.get('parameters') or {'type': 'object', 'properties': {}}))
    return tuple(messages), tuple(tools)


def render_response(response: ChatResponse) -> dict:
    message = {'role': 'assistant', 'content': response.content or None}
    if response.tool_calls:
        message['tool_calls'] = [{'id': call.id, 'type': 'function',
                                  'function': {'name': call.name, 'arguments': call.arguments}}
                                 for call in response.tool_calls]
    usage = response.usage
    return {'id': response.completion_id or 'channel', 'object': 'chat.completion', 'model': response.model,
            'choices': [{'index': 0, 'message': message, 'finish_reason': response.finish_reason.value}],
            'usage': None if usage is None else {'prompt_tokens': usage.prompt_tokens,
                                                 'completion_tokens': usage.completion_tokens,
                                                 'total_tokens': usage.total_tokens}}


class _Handler(BaseHTTPRequestHandler):
    server: '_Server'

    def log_message(self, *args) -> None:
        pass

    def address_string(self) -> str:
        return 'container'

    def _reply(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if self.path.split('?')[0] not in (CHAT_ROUTE, '/chat/completions'):
            return self._reply(404, {'error': {'message': 'unknown route'}})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            messages, tools = parse_request(json.loads(self.rfile.read(length)))
        except (ValueError, KeyError, TypeError, AttributeError):
            return self._reply(400, {'error': {'message': 'invalid chat request'}})
        try:
            result = self.server.session.complete(messages, tools)
        except SessionClosed as closed:
            return self._reply(409, {'error': {'message': f'session ended: {closed}', 'type': 'session_ended'}})
        except ValueError as error:
            return self._reply(400, {'error': {'message': str(error)}})
        if result.status is not ProviderStatus.COMPLETED or result.response is None:
            return self._reply(502, {'error': {'message': f'model call failed: {result.status.value}'}})
        self._reply(200, render_response(result.response))


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    session: ChannelSession


class ModelChannel:
    """Serve one session on a Unix socket that is bind-mounted into the container."""

    def __init__(self, session: ChannelSession, socket_path: str | Path, *, owner: tuple[int, int] | None = None):
        self.session = session
        self.path = Path(socket_path)
        self._server = _Server(str(self.path), _Handler)
        self._server.session = session
        os.chmod(self.path, 0o660 if owner else 0o666)
        if owner is not None and os.geteuid() == 0:
            os.chown(self.path, *owner)
        self._thread = threading.Thread(target=self._server.serve_forever, name='model-channel', daemon=True)

    def __enter__(self) -> 'ModelChannel':
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self.session.close()
        self._server.shutdown()
        self._server.server_close()
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
