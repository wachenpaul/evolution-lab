"""One approved local proposal from public coding instructions into quarantine."""

from __future__ import annotations

import ast
from dataclasses import asdict, dataclass, field
from enum import Enum
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event
import time

from .benchmarks import Difficulty, Family
from .coding_fixtures import generate_coding_case
from .control import ControlLedger, WorkerCancellation
from .evaluation import Split
from .fixture_agent import FixtureProvider, _reported_usage
from .local_provider import ChatMessage, ChatRequest, FunctionTool, InferenceResult, LocalProvider, MessageRole, ProviderStatus
from .provider_protocol import ChatResponse, FinishReason, StreamProtocolError
from .run_manifest import RunManifest, SHA256


_ENTRY = {Family.NORMALIZE_TAGS: 'tags', Family.INVOICE_CALCULATOR: 'invoice'}
_TOOL = FunctionTool('submit_source', 'Submit one standalone Python module as source text.',
                     {'type': 'object', 'properties': {'source': {'type': 'string'}}, 'required': ['source'],
                      'additionalProperties': False})
_WALL = 30
_PROMPT_VERSION = 1


@dataclass(frozen=True, slots=True)
class ProposalPlan:
    family: Family
    model: str
    seed: int
    token_limit: int
    completion_limit: int
    endpoint: str | None = None

    def __post_init__(self):
        if (type(self.family) is not Family or self.family not in _ENTRY or type(self.model) is not str
                or not self.model.strip() or len(self.model) > 256 or not self.model.isprintable()
                or type(self.seed) is not int or not 0 <= self.seed < 2**31
                or type(self.token_limit) is not int or type(self.completion_limit) is not int
                or not 1 <= self.completion_limit <= min(self.token_limit, 4096) or self.token_limit > 65_536):
            raise ValueError('proposal requires a supported public coding family and bounded model request')
        if self.endpoint is not None:
            LocalProvider(self.endpoint, max_attempts=1)

    @property
    def sha256(self) -> str:
        record = [_PROMPT_VERSION, self.family.value, self.model, self.seed, self.token_limit, self.completion_limit, _WALL, self.endpoint]
        return hashlib.sha256(json.dumps(record, separators=(',', ':')).encode()).hexdigest()

    def request(self) -> ChatRequest:
        public = generate_coding_case(self.family, Difficulty.L3, self.seed, Split.TRAIN).public_task
        instructions = (f'Implement {_ENTRY[self.family]} in a standalone Python module for this synthetic task. '
                        'Use the specification below for the behavior on each example. The trusted runner handles JSON I/O. '
                        'Submit the source with the provided tool.\n\n' + public.instructions)
        messages = (ChatMessage(MessageRole.USER, instructions),)
        return ChatRequest(self.model, messages, self.completion_limit, (_TOOL,), seed=self.seed)

    def specification(self) -> dict:
        return {'schema_version': 1, 'family': self.family.value, 'model': self.model, 'seed': self.seed,
                'benchmark_suite_sha256': self.sha256, 'token_limit': self.token_limit, 'completion_limit': self.completion_limit,
                'job_wall_seconds': _WALL, 'steps': 1}


class ProposalOutcome(str, Enum):
    QUARANTINED = 'quarantined'
    REJECTED = 'rejected'
    CANCELLED = 'cancelled'
    RECOVERY_REQUIRED = 'recovery_required'


@dataclass(frozen=True, slots=True)
class ProposalResult:
    outcome: ProposalOutcome
    source_sha256: str | None = None
    source: bytes | None = field(default=None, repr=False)

    def write_private_source(self, path: Path) -> None:
        if self.outcome is not ProposalOutcome.QUARANTINED or self.source is None:
            raise ValueError('only a quarantined source can be exported for review')
        with NamedTemporaryFile(dir=path.parent, prefix='.coding-proposal-', delete=False) as pending:
            staged = Path(pending.name)
            try:
                pending.write(self.source)
                pending.flush()
                os.fsync(pending.fileno())
                pending.close()
                os.link(staged, path)
            finally:
                staged.unlink()


def _source(output: ChatResponse, family: Family) -> bytes | None:
    if output.finish_reason is not FinishReason.TOOL_CALLS or output.refusal or len(output.tool_calls) != 1:
        return None
    call = output.tool_calls[0]
    if call.name != _TOOL.name or len(call.arguments) > 65_536:
        return None
    try:
        arguments = call.decode_arguments()
        if set(arguments) != {'source'} or type(arguments['source']) is not str:
            return None
        raw = arguments['source'].encode('utf-8')
        if not 1 <= len(raw) <= 16_384:
            return None
        tree = ast.parse(raw.decode('utf-8'), mode='exec')
    except (StreamProtocolError, SyntaxError, RecursionError, ValueError):
        return None
    if not any(isinstance(node, ast.FunctionDef) and node.name == _ENTRY[family] for node in tree.body):
        return None
    return raw


def propose_coding_source(ledger: ControlLedger, run_id: str, manifest: RunManifest, plan: ProposalPlan,
                          preflight_sha256: str, provider: FixtureProvider, *, cancellation: Event | None = None) -> ProposalResult:
    """Consume exactly one planned request. Candidate code remains quarantined data."""
    if (type(manifest) is not RunManifest or type(plan) is not ProposalPlan or type(preflight_sha256) is not str
            or not SHA256.fullmatch(preflight_sha256)):
        raise ValueError('proposal requires a pinned run plan and independently recorded preflight')
    run = ledger.view(run_id)
    if (run['manifest'] != asdict(manifest) or run['preflight_ref'] != preflight_sha256
            or manifest.benchmark_suite_sha256 != plan.sha256 or manifest.seed != plan.seed):
        raise ValueError('proposal differs from the approved run plan')
    job = 'coding-proposal'
    signal = WorkerCancellation(ledger, run_id, job, cancellation)
    ledger.reserve(run_id, job, tokens=plan.token_limit, steps=1, wall_seconds=_WALL)
    try:
        response = provider.complete(plan.request(), deadline=time.monotonic() + _WALL, cancellation=signal)
    except BaseException:
        ledger.mark_worker_uncertain(run_id, job)
        raise
    if (type(response) is not InferenceResult or response.status is not ProviderStatus.COMPLETED
            or type(response.response) is not ChatResponse or response.response.model != plan.model):
        if type(response) is InferenceResult and response.status is ProviderStatus.COMPLETION_LIMIT_EXCEEDED:
            measured = _reported_usage(response.overrun_usage)
            if measured is not None:
                ledger.settle(run_id, job, outcome='FAILED', tokens=measured, steps=1, cleanup_verified=True)
                return ProposalResult(ProposalOutcome.REJECTED)
        if type(response) is InferenceResult and response.attempts == 0:
            ledger.settle(run_id, job, outcome='CANCELLED', tokens=0, steps=0, cleanup_verified=True)
            return ProposalResult(ProposalOutcome.CANCELLED)
        ledger.mark_worker_uncertain(run_id, job)
        return ProposalResult(ProposalOutcome.RECOVERY_REQUIRED)

    output = response.response
    used = _reported_usage(output.usage)
    if signal.is_set() or not ledger.worker_may_continue(run_id, job):
        ledger.settle(run_id, job, outcome='CANCELLED', tokens=used, steps=1, cleanup_verified=True)
        return ProposalResult(ProposalOutcome.CANCELLED)
    source = None
    if used is not None and used <= plan.token_limit and output.usage.completion_tokens <= plan.completion_limit:
        source = _source(output, plan.family)
    ledger.settle(run_id, job, outcome='COMPLETED' if source is not None else 'FAILED', tokens=used,
                  steps=1, cleanup_verified=True)
    if source is None:
        return ProposalResult(ProposalOutcome.REJECTED)
    return ProposalResult(ProposalOutcome.QUARANTINED, hashlib.sha256(source).hexdigest(), source)
