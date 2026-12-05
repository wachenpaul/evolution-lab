"""Ledger admission for one approved model-driven synthetic training fixture."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
from threading import Event

from .archive import ActivityArchive, ActivityDraft, ActivityKind
from .benchmarks import BenchmarkCase
from .control import ControlLedger, WorkerCancellation
from .evaluation import Split, Verdict
from .fixture_agent import AgentBudget, AgentOutcome, AgentResult, FixtureProvider, evaluate_fixture
from .run_manifest import RunManifest, SHA256


@dataclass(frozen=True, slots=True)
class AgentFixtureJob:
    job_id: str
    case: BenchmarkCase = field(repr=False)
    model: str
    budget: AgentBudget

    def __post_init__(self):
        ActivityDraft('fixture', ActivityKind.JOB_STARTED, job_id=self.job_id, split=Split.TRAIN)
        if (type(self.case) is not BenchmarkCase or self.case.request.split is not Split.TRAIN
                or type(self.budget) is not AgentBudget or type(self.model) is not str
                or not self.model.strip() or len(self.model) > 256 or not self.model.isprintable()):
            raise ValueError('agent fixture job requires a bounded training case, model and budget')

    @property
    def sha256(self) -> str:
        payload = [1, self.job_id, self.case.sha256, self.model, asdict(self.budget)]
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('ascii')).hexdigest()


def execute_agent_fixture_job(ledger: ControlLedger, run_id: str, manifest: RunManifest, job: AgentFixtureJob,
                              approval_sha256: str, provider: FixtureProvider, *, archive: ActivityArchive | None = None,
                              cancellation: Event | None = None) -> AgentResult:
    """Run one fixed tool broker after trusted host and provider preflight.

    The supervisor supplies the provider it verified against the manifest. The
    approved provider contract must treat a validated terminal frame as proof
    that this inference request is finished. Ambiguous transport never settles
    a reservation automatically.
    """
    if (type(manifest) is not RunManifest or type(job) is not AgentFixtureJob or type(approval_sha256) is not str
            or SHA256.fullmatch(approval_sha256) is None):
        raise ValueError('typed agent fixture and recorded preflight approval required')
    signal = WorkerCancellation(ledger, run_id, job.job_id, cancellation)
    run = ledger.view(run_id)
    if (run['manifest'] != asdict(manifest) or run['preflight_ref'] != approval_sha256
            or manifest.benchmark_suite_sha256 != job.sha256 or manifest.seed != job.case.request.seed):
        raise ValueError('synthetic agent job is outside the approved run plan')
    budget = job.budget
    ledger.reserve(run_id, job.job_id, tokens=budget.reported_token_limit,
                   steps=budget.max_turns + budget.max_tool_calls, wall_seconds=budget.wall_seconds)
    try:
        result = evaluate_fixture(job.case, provider, model=job.model, budget=budget, cancellation=signal)
    except BaseException:
        ledger.mark_worker_uncertain(run_id, job.job_id)
        raise
    if not result.provider_idle:
        ledger.mark_worker_uncertain(run_id, job.job_id)
        return result
    if signal.is_set() or not ledger.worker_may_continue(run_id, job.job_id):
        result = replace(result, outcome=AgentOutcome.CANCELLED, evaluation=None)
    if result.outcome is AgentOutcome.CANCELLED:
        status, event = 'CANCELLED', ActivityKind.JOB_CANCELLED
    elif result.evaluation is not None and result.evaluation.verdict is not Verdict.INVALID_OBSERVATION:
        status, event = 'COMPLETED', ActivityKind.JOB_FINISHED
    else:
        status, event = 'FAILED', ActivityKind.JOB_FAILED
    ledger.settle(run_id, job.job_id, outcome=status, tokens=result.reported_tokens,
                  steps=result.turns + result.tool_calls, cleanup_verified=True)
    if archive is not None:
        payload = {'outcome': result.outcome.value, 'turns': result.turns, 'tool_calls': result.tool_calls}
        if result.evaluation is not None:
            payload.update(verdict=result.evaluation.verdict.value, score=result.evaluation.score)
        archive.append(ActivityDraft(run_id, event, job_id=job.job_id, split=Split.TRAIN),
                       payload=json.dumps(payload, sort_keys=True).encode())
    return result
