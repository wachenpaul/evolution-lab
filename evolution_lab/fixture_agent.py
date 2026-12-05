"""One bounded model-driven task against an allowlisted synthetic fixture.

The caller supplies the approved provider, cancellation and admission. No real
web, file, shell or mutation tools are available. The supervisor still owns
backend preflight and hardware approval.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
import json
from threading import Event
import time
from typing import Callable, Protocol

from .benchmarks import BenchmarkCase, BenchmarkError, FixtureSession
from .evaluation import Evaluation
from .local_provider import ChatMessage, ChatRequest, FunctionTool, InferenceResult, MessageRole, ProviderStatus
from .provider_protocol import ChatResponse, FinishReason, StreamProtocolError, TokenUsage, ToolCall


class FixtureProvider(Protocol):
    def complete(self, request: ChatRequest, *, deadline: float,
                 cancellation: Event | None) -> InferenceResult: ...


class AgentOutcome(str, Enum):
    EVALUATED = 'evaluated'
    CANCELLED = 'cancelled'
    TIMED_OUT = 'timed_out'
    BUDGET_EXHAUSTED = 'budget_exhausted'
    USAGE_UNAVAILABLE = 'usage_unavailable'
    PROTOCOL_ERROR = 'protocol_error'
    PROVIDER_FAILURE = 'provider_failure'
    TOOL_FAILURE = 'tool_failure'


@dataclass(frozen=True, slots=True)
class AgentBudget:
    max_turns: int
    max_tool_calls: int
    reported_token_limit: int
    completion_limit: int
    wall_seconds: int

    def __post_init__(self):
        limits = ((self.max_turns, 16), (self.max_tool_calls, 16), (self.reported_token_limit, 65_536),
                  (self.completion_limit, 4096), (self.wall_seconds, 120))
        if any(type(value) is not int or not 1 <= value <= maximum for value, maximum in limits):
            raise ValueError('invalid synthetic agent budget')


@dataclass(frozen=True, slots=True)
class AgentResult:
    outcome: AgentOutcome
    turns: int
    tool_calls: int
    reported_tokens: int | None
    evaluation: Evaluation | None = None
    provider_idle: bool = True


_SYSTEM = ('Work on the supplied synthetic task using only the listed fixture actions. '
           'Use one tool action at a time with an object containing a value. '
           'When finished, return your final response.')
_SCALAR_TYPES = {str: 'string', int: 'integer', bool: 'boolean'}
_PROVIDER_OUTCOMES = {
    ProviderStatus.CANCELLED: AgentOutcome.CANCELLED,
    ProviderStatus.DEADLINE_EXCEEDED: AgentOutcome.TIMED_OUT,
    ProviderStatus.COMPLETION_LIMIT_EXCEEDED: AgentOutcome.BUDGET_EXHAUSTED,
    ProviderStatus.PROTOCOL_ERROR: AgentOutcome.PROTOCOL_ERROR,
}


def _tools(session: FixtureSession) -> tuple[FunctionTool, ...]:
    return tuple(
        FunctionTool(name, f'Apply the {name} action to this synthetic fixture.',
                     {'type': 'object', 'properties': {'value': {'type': _SCALAR_TYPES[scalar]}},
                      'required': ['value'], 'additionalProperties': False})
        for name, scalar in session.public_actions()
    )


def _reported_usage(usage: TokenUsage | None) -> int | None:
    if type(usage) is not TokenUsage:
        return None
    if type(usage.prompt_tokens) is not int or type(usage.completion_tokens) is not int:
        return None
    if usage.prompt_tokens < 0 or usage.completion_tokens < 0:
        return None
    total = usage.prompt_tokens + usage.completion_tokens
    return total if usage.total_tokens is None or (type(usage.total_tokens) is int and usage.total_tokens == total) else None


def _interrupted(deadline: float, cancellation: Event | None) -> AgentOutcome | None:
    if cancellation is not None and cancellation.is_set():
        return AgentOutcome.CANCELLED
    return AgentOutcome.TIMED_OUT if time.monotonic() >= deadline else None


class ToolRejected(ValueError):
    """The model's tool arguments violate the declared tool contract."""


class ToolFailure(RuntimeError):
    """The trusted tool surface could not complete a valid call."""


@dataclass(frozen=True, slots=True)
class AgentEvent:
    """One observed model turn or tool execution, in monotonic seconds."""

    kind: str
    turn: int
    started: float
    finished: float
    status: str
    step: int | None = None
    tool: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class AgentObserver(Protocol):
    def record(self, event: AgentEvent) -> None: ...


def _notify(observer: AgentObserver | None, event: AgentEvent) -> None:
    if observer is not None:
        observer.record(event)


def run_tool_session(provider: FixtureProvider, *, model: str, budget: AgentBudget, messages: list[ChatMessage],
                     tools: tuple[FunctionTool, ...], act: Callable[[str, dict], str],
                     evaluate: Callable[[], Evaluation], deadline: float, cancellation: Event | None = None,
                     observer: AgentObserver | None = None) -> AgentResult:
    """Drive one bounded tool-calling session and score the trusted state.

    ``act`` executes one validated call and returns the tool message. It raises
    ``ToolRejected`` before any side effect when the arguments break the tool
    contract. Reported token accounting includes prompt and completion use.
    The provider enforces an output request cap. A reported total overrun or
    missing usage ends the session before further actions, because usage is
    observed after I/O.
    """
    allowed_names = {tool.name for tool in tools}
    spent = actions = turns = 0
    used_ids: set[str] = set()

    def finish(outcome: AgentOutcome, *, evaluation: Evaluation | None = None, unknown_usage: bool = False,
               provider_idle: bool = True):
        return AgentResult(outcome, turns, actions, None if unknown_usage else spent, evaluation, provider_idle)

    while turns < budget.max_turns and spent < budget.reported_token_limit:
        interruption = _interrupted(deadline, cancellation)
        if interruption is not None:
            return finish(interruption)
        limit = min(budget.completion_limit, budget.reported_token_limit - spent)
        request = ChatRequest(model, tuple(messages), limit, tools)
        started = time.monotonic()
        response = provider.complete(request, deadline=deadline, cancellation=cancellation)
        turns += 1
        if type(response) is not InferenceResult:
            _notify(observer, AgentEvent('turn', turns, started, time.monotonic(), 'protocol_error'))
            return finish(AgentOutcome.PROTOCOL_ERROR, unknown_usage=True, provider_idle=False)
        usage = response.response.usage if type(response.response) is ChatResponse else response.overrun_usage
        _notify(observer, AgentEvent(
            'turn', turns, started, time.monotonic(), response.status.value,
            prompt_tokens=usage.prompt_tokens if type(usage) is TokenUsage else None,
            completion_tokens=usage.completion_tokens if type(usage) is TokenUsage else None))
        if response.status is not ProviderStatus.COMPLETED:
            used = _reported_usage(response.overrun_usage)
            if used is not None:
                spent += used
            outcome = _PROVIDER_OUTCOMES.get(response.status, AgentOutcome.PROVIDER_FAILURE)
            idle = response.attempts == 0 or (response.status is ProviderStatus.COMPLETION_LIMIT_EXCEEDED and used is not None)
            return finish(outcome, unknown_usage=used is None and response.attempts > 0, provider_idle=idle)

        output = response.response
        if type(output) is not ChatResponse or output.model != model:
            return finish(AgentOutcome.PROTOCOL_ERROR, unknown_usage=True, provider_idle=False)
        used = _reported_usage(output.usage)
        if used is None:
            return finish(AgentOutcome.USAGE_UNAVAILABLE, unknown_usage=True)
        spent += used
        interruption = _interrupted(deadline, cancellation)
        if interruption is not None:
            return finish(interruption)
        if spent > budget.reported_token_limit or output.usage.completion_tokens > limit:
            return finish(AgentOutcome.BUDGET_EXHAUSTED)
        if output.finish_reason is FinishReason.STOP and not output.tool_calls:
            return finish(AgentOutcome.EVALUATED, evaluation=evaluate())
        if output.finish_reason is FinishReason.LENGTH:
            return finish(AgentOutcome.BUDGET_EXHAUSTED)
        if output.finish_reason is not FinishReason.TOOL_CALLS or len(output.tool_calls) != 1:
            return finish(AgentOutcome.PROTOCOL_ERROR)
        if actions >= budget.max_tool_calls:
            return finish(AgentOutcome.BUDGET_EXHAUSTED)
        call = output.tool_calls[0]
        if (type(call) is not ToolCall or call.name not in allowed_names or not call.id.strip() or len(call.id) > 256
                or call.id in used_ids or len(call.arguments) > 4096):
            return finish(AgentOutcome.PROTOCOL_ERROR)
        try:
            values = call.decode_arguments()
        except StreamProtocolError:
            return finish(AgentOutcome.PROTOCOL_ERROR)
        started = time.monotonic()
        try:
            acknowledgement = act(call.name, values)
        except ToolRejected:
            return finish(AgentOutcome.PROTOCOL_ERROR)
        except ToolFailure:
            return finish(_interrupted(deadline, cancellation) or AgentOutcome.TOOL_FAILURE)
        actions += 1
        used_ids.add(call.id)
        _notify(observer, AgentEvent('tool', turns, started, time.monotonic(),
                                     'accepted' if '"accepted":true' in acknowledgement else 'rejected',
                                     step=actions, tool=call.name))
        messages.extend((ChatMessage(MessageRole.ASSISTANT, tool_calls=(call,)),
                         ChatMessage(MessageRole.TOOL, acknowledgement, tool_call_id=call.id)))

    return finish(AgentOutcome.BUDGET_EXHAUSTED)


def evaluate_fixture(case: BenchmarkCase, provider: FixtureProvider, *, model: str, budget: AgentBudget,
                     cancellation: Event | None = None, observer: AgentObserver | None = None) -> AgentResult:
    """Apply one approved model session to a fresh fixture and score trusted state."""
    if type(case) is not BenchmarkCase or type(budget) is not AgentBudget:
        raise ValueError('typed synthetic case and admission budget required')
    if type(model) is not str or not model.strip() or len(model) > 256:
        raise ValueError('invalid fixture model identity')
    deadline = time.monotonic() + budget.wall_seconds
    session = case.open_session()
    public_task = json.dumps(asdict(case.public_task), ensure_ascii=True, separators=(',', ':'))
    messages = [ChatMessage(MessageRole.SYSTEM, _SYSTEM), ChatMessage(MessageRole.USER, public_task)]

    def act(name: str, values: dict) -> str:
        if set(values) != {'value'}:
            raise ToolRejected('fixture actions take exactly one value')
        try:
            session.apply(name, values['value'])
        except BenchmarkError:
            return '{"accepted":false}'
        return '{"accepted":true}'

    return run_tool_session(provider, model=model, budget=budget, messages=messages, tools=_tools(session), act=act,
                            evaluate=lambda: case.evaluate(session), deadline=deadline, cancellation=cancellation,
                            observer=observer)
