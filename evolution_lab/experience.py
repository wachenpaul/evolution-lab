"""Offline training-trace analysis for evidence-linked capability proposals.

A trusted caller provides the immutable event references, approval and split.
Only approved training is analyzed. Results contain typed observations and
source references, never scripts, arguments or archived transcript text.
"""

from __future__ import annotations

import ast
import hashlib
import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from itertools import groupby

from .evaluation import Split
from .run_manifest import MAX_SAFE_INTEGER, SHA256


MAX_TRACE_STEPS = 4_096
MAX_TRAINING_STEPS = 20_000
MAX_TRAINING_TRACES = 200
MAX_SOURCE_SPANS = 16
MAX_FINDINGS = 40
MAX_SCRIPT_BYTES = 8_192


class Tool(Enum):
    READ_FILE = 'read_file'
    EDIT_FILE = 'edit_file'
    RUN_CHECK = 'run_check'
    BROWSE = 'browse'
    INSPECT = 'inspect'
    PRODUCE_ARTIFACT = 'produce_artifact'


class ErrorClass(Enum):
    TIMEOUT = 'timeout'
    TOOL_UNAVAILABLE = 'tool_unavailable'
    INVALID_INPUT = 'invalid_input'
    CHECK_FAILED = 'check_failed'
    NO_PROGRESS = 'no_progress'
    INFRASTRUCTURE = 'infrastructure'


class Finding(Enum):
    REPEATED_READ = 'repeated_read'
    ERROR_LOOP = 'error_loop'
    WORKFLOW = 'workflow'
    SCRIPT_REUSE = 'script_reuse'


def _digest(value):
    return type(value) is str and SHA256.fullmatch(value) is not None


@dataclass(frozen=True, slots=True)
class ToolStep:
    event: int
    tool: Tool
    wall_seconds: float
    subject_sha256: str | None = None
    script_sha256: str | None = None
    error: ErrorClass | None = None

    def __post_init__(self):
        if (type(self.event) is not int or not 1 <= self.event <= MAX_SAFE_INTEGER
            or type(self.tool) is not Tool
            or type(self.wall_seconds) not in (int, float) or not 0 <= self.wall_seconds <= MAX_SAFE_INTEGER
            or (self.error is not None and type(self.error) is not ErrorClass)
            or any(value is not None and not _digest(value) for value in (self.subject_sha256, self.script_sha256))):
            raise ValueError('invalid typed tool step')


@dataclass(frozen=True, slots=True)
class ToolMetadata:
    """Redacted measurements recorded by the trusted tool broker."""

    tool: Tool
    wall_seconds: float
    subject_sha256: str | None = None
    script_sha256: str | None = None
    error: ErrorClass | None = None

    def __post_init__(self):
        self.bind(1)

    def bind(self, event: int) -> ToolStep:
        return ToolStep(event, self.tool, self.wall_seconds, self.subject_sha256, self.script_sha256, self.error)


@dataclass(frozen=True, slots=True)
class Trace:
    sha256: str
    split: Split
    approved: bool
    steps: tuple[ToolStep, ...]

    def __post_init__(self):
        if (not _digest(self.sha256) or type(self.split) is not Split or type(self.approved) is not bool
            or type(self.steps) is not tuple or len(self.steps) > MAX_TRACE_STEPS
            or any(type(step) is not ToolStep for step in self.steps)):
            raise ValueError('invalid typed trace')
        if any(before.event >= after.event for before, after in zip(self.steps, self.steps[1:])):
            raise ValueError('trace event references must increase strictly')


@dataclass(frozen=True, slots=True)
class TraceSpan:
    trace_sha256: str
    events: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Opportunity:
    kind: Finding
    tools: tuple[Tool, ...]
    error: ErrorClass | None
    sources: tuple[TraceSpan, ...]
    occurrences: int
    observed_seconds: float
    validation: str
    regression_risk: str


_FOLLOW_UP = {
    Finding.REPEATED_READ: (
        'Test a read cache against fresh cases and verify that an intervening edit invalidates it.',
        'A stale version could reach later actions.',
    ),
    Finding.ERROR_LOOP: (
        'Repeat the fixture with the same failure class and verify bounded progress and an explicit stop.',
        'A checkpoint could stop a recoverable task prematurely.',
    ),
    Finding.WORKFLOW: (
        'Test a scripted version of the sequence on fresh fixtures including a failed intermediate step.',
        'An equivalent sequence of tool names can have different prerequisites and outcomes.',
    ),
    Finding.SCRIPT_REUSE: (
        'Run the reviewed script candidate on fresh inputs and exercise failure paths.',
        'A changed dependency or runtime state could change behavior.',
    ),
}


def script_ast_fingerprint(source: str) -> str:
    """Fingerprint a bounded Python AST from an approved training source without executing it."""
    if type(source) is not str or len(source) > MAX_SCRIPT_BYTES or not source.strip():
        raise ValueError('invalid or oversized Python source')
    try:
        if len(source.encode('utf-8')) > MAX_SCRIPT_BYTES:
            raise ValueError('oversized UTF-8 input')
        canonical = ast.dump(ast.parse(source), include_attributes=False)
    except (SyntaxError, ValueError, RecursionError):
        raise ValueError('invalid or oversized Python source') from None
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def _occurrence(trace, steps):
    return (TraceSpan(trace.sha256, tuple(step.event for step in steps)),
            math.fsum(step.wall_seconds for step in steps))


def _finding(kind, tools, error, occurrences):
    ordered = sorted(occurrences, key=lambda item: (item[0].trace_sha256, item[0].events))
    validation, risk = _FOLLOW_UP[kind]
    return Opportunity(kind, tools, error, tuple(ref for ref, _ in ordered[:MAX_SOURCE_SPANS]),
                       len(ordered), math.fsum(seconds for _, seconds in ordered), validation, risk)


def mine_experience(traces: Iterable[Trace], *, max_findings: int = MAX_FINDINGS) -> tuple[Opportunity, ...]:
    """Group cited observations. Observed duration never represents predicted savings."""
    if type(max_findings) is not int or not 1 <= max_findings <= MAX_FINDINGS:
        raise ValueError('invalid experience result limit')
    approved = {}
    step_count = 0
    for trace in traces:
        if type(trace) is not Trace:
            raise ValueError('typed trusted trace required')
        if trace.split is not Split.TRAIN or not trace.approved:
            continue
        step_count += len(trace.steps)
        if (trace.sha256 in approved or len(approved) >= MAX_TRAINING_TRACES or step_count > MAX_TRAINING_STEPS):
            raise ValueError('duplicate trace or experience input limit exceeded')
        approved[trace.sha256] = trace

    repeated = defaultdict(list)
    workflows = defaultdict(list)
    scripts = defaultdict(list)
    for trace in approved.values():
        for (tool, error, subject), steps in groupby(trace.steps, key=lambda s: (s.tool, s.error, s.subject_sha256)):
            group = tuple(steps)
            if tool is Tool.READ_FILE and subject is not None and error is None and len(group) >= 2:
                repeated[(Finding.REPEATED_READ, tool, error, subject)].append(_occurrence(trace, group))
            if error not in (None, ErrorClass.INFRASTRUCTURE) and len(group) >= 3:
                repeated[(Finding.ERROR_LOOP, tool, error, subject)].append(_occurrence(trace, group))

        last_end = {}
        for start in range(len(trace.steps) - 2):
            steps = trace.steps[start:start + 3]
            tools = tuple(step.tool for step in steps)
            if start >= last_end.get(tools, 0) and all(step.error is None for step in steps):
                workflows[tools].append(_occurrence(trace, steps))
                last_end[tools] = start + len(steps)

        for step in trace.steps:
            if step.error is None and step.script_sha256 is not None:
                scripts[(step.tool, step.script_sha256)].append(_occurrence(trace, (step,)))

    findings = [_finding(kind, (tool,), error, items) for (kind, tool, error, _), items in repeated.items()]
    findings.extend(_finding(Finding.WORKFLOW, tools, None, items) for tools, items in workflows.items()
                    if len({ref.trace_sha256 for ref, _ in items}) >= 2)
    findings.extend(_finding(Finding.SCRIPT_REUSE, (tool,), None, items) for (tool, _), items in scripts.items()
                    if len({ref.trace_sha256 for ref, _ in items}) >= 2)
    return tuple(sorted(findings, key=lambda finding: (
        -finding.observed_seconds, finding.kind.value, tuple(tool.value for tool in finding.tools),
        tuple((ref.trace_sha256, ref.events) for ref in finding.sources),
    ))[:max_findings])
