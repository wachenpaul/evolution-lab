"""One bounded model session that solves a synthetic web task in real Chromium.

The model sees the public task and indexed page observations. Its tool calls
become validated browser actions on the trusted host (see ``browser_broker``).
The fixture state and its verifier never leave this process. The model's own
claims never replace the independent verdict.
"""

from __future__ import annotations

from dataclasses import asdict
import json
from threading import Event
import time

from .benchmarks import BenchmarkCase, BenchmarkError
from .browser_broker import (MAX_ELEMENTS, MAX_VALUE, BrowserError, BrowserSession, ChromiumLauncher,
                             valid_action_arguments)
from .browser_fixture import BrowserFixture
from .fixture_agent import (AgentBudget, AgentObserver, AgentOutcome, AgentResult, FixtureProvider, ToolFailure,
                            ToolRejected, run_tool_session)
from .local_provider import ChatMessage, FunctionTool, MessageRole


MAX_OBSERVATION_BYTES = None  # optional tool-message cap; None means unlimited
_SYSTEM = ('Work on the synthetic web page using only the browser tools. Elements are identified by the index '
           'shown in the latest page observation. Fill or select a field, then click the button that applies it. '
           'When the task is done, return your final response.')
_INDEX = {'type': 'integer', 'minimum': 0} | ({} if MAX_ELEMENTS is None else {'maximum': MAX_ELEMENTS - 1})
_VALUE = {'type': 'string'} | ({} if MAX_VALUE is None else {'maxLength': MAX_VALUE})
BROWSER_TOOLS = (
    FunctionTool('browser_observe', 'Read the current page and its indexed interactive elements.',
                 {'type': 'object', 'properties': {}, 'additionalProperties': False}),
    FunctionTool('browser_fill', 'Type a value into an indexed text or number field.',
                 {'type': 'object', 'properties': {'index': _INDEX, 'value': _VALUE},
                  'required': ['index', 'value'], 'additionalProperties': False}),
    FunctionTool('browser_select', 'Choose an option value in an indexed select field.',
                 {'type': 'object', 'properties': {'index': _INDEX, 'value': _VALUE},
                  'required': ['index', 'value'], 'additionalProperties': False}),
    FunctionTool('browser_click', 'Click an indexed button or link.',
                 {'type': 'object', 'properties': {'index': _INDEX}, 'required': ['index'],
                  'additionalProperties': False}),
)
_ACTIONS = {'browser_fill': 'fill', 'browser_select': 'select', 'browser_click': 'click'}


def _encode(accepted: bool, page: dict) -> str:
    """Encode one tool message; with a cap, trim page text first and elements second."""
    page = dict(page)
    while True:
        text = json.dumps({'accepted': accepted, 'page': page}, ensure_ascii=True, separators=(',', ':'))
        if MAX_OBSERVATION_BYTES is None or len(text) <= MAX_OBSERVATION_BYTES:
            return text
        if len(page.get('text', '')) > 500:
            page['text'] = page['text'][:len(page['text']) // 2]
        elif page.get('elements'):
            page['elements'] = page['elements'][:len(page['elements']) // 2]
        else:
            return json.dumps({'accepted': accepted, 'page': {}}, separators=(',', ':'))


def _arguments(name: str, values: dict) -> tuple[int, str]:
    expected = {'browser_observe': set(), 'browser_click': {'index'}}.get(name, {'index', 'value'})
    if set(values) != expected:
        raise ToolRejected('browser tool arguments do not match the declared schema')
    index = values.get('index', 0)
    value = values.get('value', '')
    if not valid_action_arguments(index, value):
        raise ToolRejected('browser tool arguments are out of range')
    return index, value


def evaluate_browser_fixture(case: BenchmarkCase, provider: FixtureProvider, *, model: str, budget: AgentBudget,
                             launcher: ChromiumLauncher, cancellation: Event | None = None,
                             observer: AgentObserver | None = None) -> AgentResult:
    """Open a fresh fixture in Chromium, run the model, then score trusted state."""
    if type(case) is not BenchmarkCase or type(budget) is not AgentBudget or type(launcher) is not ChromiumLauncher:
        raise ValueError('typed browser case, admission budget and approved Chromium required')
    if type(model) is not str or not model.strip() or len(model) > 256:
        raise ValueError('invalid fixture model identity')
    try:
        fixture = BrowserFixture(case)
    except BenchmarkError:
        raise ValueError('browser sessions require a synthetic browser family') from None
    deadline = time.monotonic() + budget.wall_seconds
    try:
        browser: BrowserSession = launcher.open(fixture, deadline=deadline, cancellation=cancellation)
    except InterruptedError:
        return AgentResult(AgentOutcome.CANCELLED, 0, 0, 0)
    except TimeoutError:
        return AgentResult(AgentOutcome.TIMED_OUT, 0, 0, 0)
    except (BrowserError, OSError):
        return AgentResult(AgentOutcome.TOOL_FAILURE, 0, 0, 0)

    with browser:
        try:
            first = browser.observe()
        except (BrowserError, TimeoutError, InterruptedError, OSError):
            return AgentResult(AgentOutcome.TOOL_FAILURE, 0, 0, 0)
        task = json.dumps({'task': asdict(case.public_task), 'page': json.loads(_encode(True, first))['page']},
                          ensure_ascii=True, separators=(',', ':'))
        messages = [ChatMessage(MessageRole.SYSTEM, _SYSTEM), ChatMessage(MessageRole.USER, task)]

        def act(name: str, values: dict) -> str:
            index, value = _arguments(name, values)
            try:
                if name == 'browser_observe':
                    return _encode(True, browser.observe())
                result = browser.act(_ACTIONS[name], index, value)
            except (BrowserError, TimeoutError, InterruptedError, OSError):
                raise ToolFailure('browser action could not be completed') from None
            return _encode(result.accepted, result.page)

        return run_tool_session(provider, model=model, budget=budget, messages=messages, tools=BROWSER_TOOLS,
                                act=act, evaluate=fixture.evaluate, deadline=deadline, cancellation=cancellation,
                                observer=observer)
