"""Trusted, cooperative reference runner for bounded synthetic fixtures.

Each explicit tick admits and advances a fixed number of fresh in-memory
sessions. The runner has no background tasks, process, network or model adapter.
Its idle acknowledgement applies only to its own local fixture sessions.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass
from enum import Enum
from threading import RLock

from .archive import ActivityArchive, ActivityDraft, ActivityKind
from .artifacts import ArtifactInfo, ArtifactKind
from .benchmarks import MAX_CASES, BenchmarkCase, BenchmarkSuite, FixtureSession
from .control import ControlError, ControlLedger
from .curriculum import CurriculumCase, CurriculumEvidence, CurriculumPolicy, CurriculumSuite, assess_frontier
from .evaluation import Evaluation, Split, TrainingEvidence, Verdict, release_training_evidence
from .run_manifest import SHA256


MAX_FIXTURE_SLOTS = 4


class FixtureRunnerError(ValueError):
    """Rejected fixture plan or supervisor operation."""


class FixtureOutcome(Enum):
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"


@dataclass(frozen=True, slots=True)
class FixtureResult:
    job_id: str
    outcome: FixtureOutcome
    steps: int
    evaluation: Evaluation | None = None
    split: Split = Split.TRAIN


_ARCHIVE_OUTCOMES = {
    FixtureOutcome.COMPLETED: ActivityKind.JOB_FINISHED,
    FixtureOutcome.FAILED: ActivityKind.JOB_FAILED,
    FixtureOutcome.CANCELLED: ActivityKind.JOB_CANCELLED,
    FixtureOutcome.TIMED_OUT: ActivityKind.JOB_CANCELLED,
}


def _fixture_curriculum(suite: BenchmarkSuite, results: tuple[FixtureResult, ...]) -> dict | None:
    cases = tuple(CurriculumCase(case.trusted_case.case_id, case.request.family.value, case.request.difficulty.value,
                                Split.TRAIN, case.sha256, anchor=case.request.seed == 7)
                  for case in suite.cases if case.request.split is Split.TRAIN)
    if not any(case.anchor for case in cases):
        return None
    curriculum = CurriculumSuite(suite.sha256, cases)
    by_id = {case.case_id: case for case in cases}
    evidence = tuple(CurriculumEvidence(suite.sha256, by_id[result.evaluation.case_id].case_sha256, result.evaluation)
                     for result in results if result.evaluation is not None and result.evaluation.split is Split.TRAIN)
    policy = CurriculumPolicy(max_difficulty=max(case.difficulty for case in cases))
    levels = sorted({(case.capability, case.difficulty) for case in cases})
    frontiers = [{'capability': capability, 'difficulty': difficulty,
                  'assessment': asdict(assess_frontier(curriculum, evidence, capability=capability,
                                                       difficulty=difficulty, policy=policy))}
                 for capability, difficulty in levels]
    return {'suite_sha256': suite.sha256, 'anchor_sha256': curriculum.anchor_sha256,
            'eligible_cases': len(cases), 'minimum_fresh_cases': policy.min_cases, 'frontiers': frontiers}


def archive_fixture_completion(archive: ActivityArchive, run_id: str, results: tuple[FixtureResult, ...],
                               report: dict, *, suite: BenchmarkSuite) -> None:
    for result in results:
        evaluation = result.evaluation
        payload = {'outcome': result.outcome.value, 'steps': result.steps}
        if evaluation is not None:
            payload.update(verdict=evaluation.verdict.value, score=evaluation.score)
        archive.append(ActivityDraft(run_id, _ARCHIVE_OUTCOMES[result.outcome], job_id=result.job_id,
                                    split=result.split), payload=json.dumps(payload, sort_keys=True).encode())
    curriculum = _fixture_curriculum(suite, results)
    artifact = dict(report, curriculum=curriculum) if curriculum is not None else report
    archive.append(ActivityDraft(run_id, ActivityKind.ARTIFACT),
                   payload=json.dumps(artifact, sort_keys=True, indent=2).encode(),
                   artifact=ArtifactInfo('fixture-report.json', ArtifactKind.TEXT))
    archive.append(ActivityDraft(run_id, ActivityKind.RUN_STOPPED))


@dataclass(frozen=True, slots=True)
class FixtureProgress:
    state: str
    pending: int
    active: int
    blocked_reason: str | None = None


@dataclass(frozen=True, slots=True)
class TrainingSummary:
    evaluated: int
    passed: int
    mean_score: float | None


@dataclass(slots=True)
class _ActiveFixture:
    case: BenchmarkCase
    session: FixtureSession
    deadline: float
    steps: int = 0


def _digest(content: object) -> str:
    encoded = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


class FixtureSupervisor:
    """Own one freshly created fixture plan and its ledger reservations."""

    @classmethod
    def prepare(cls, ledger: ControlLedger, run_id: str, suite: BenchmarkSuite, *,
                parallelism: int, job_wall_seconds: int, run_wall_seconds: int,
                monotonic: Callable[[], float] = time.monotonic, publication_sha256: str | None = None) -> FixtureSupervisor:
        """Create and preflight a synthetic run without starting admission."""
        return cls(ledger, run_id, suite, parallelism, job_wall_seconds, run_wall_seconds, monotonic, publication_sha256)

    def __init__(self, ledger: ControlLedger, run_id: str, suite: BenchmarkSuite, parallelism: int,
                 job_wall_seconds: int, run_wall_seconds: int, monotonic: Callable[[], float],
                 publication_sha256: str | None = None):
        if type(suite) is not BenchmarkSuite or not 1 <= len(suite.cases) <= MAX_CASES:
            raise FixtureRunnerError("fixture run requires a bounded suite")
        if type(parallelism) is not int or not 1 <= parallelism <= MAX_FIXTURE_SLOTS:
            raise FixtureRunnerError("unsupported fixture slot count")
        if (type(job_wall_seconds) is not int or type(run_wall_seconds) is not int
            or not 1 <= job_wall_seconds <= run_wall_seconds
        ):
            raise FixtureRunnerError("fixture and run deadlines must be positive and ordered")
        job_plan = tuple((f"fixture-{index:04d}", case) for index, case in enumerate(suite.cases, 1))
        steps = [len(case._reference) for case in suite.cases]
        if any(not count for count in steps):
            raise FixtureRunnerError("planned fixture has no reference actions")
        manifest = {
            "schema_version": 1,
            "mode": "synthetic-fixtures",
            "suite_version": suite.version,
            "suite_sha256": suite.sha256,
            "plan_sha256": _digest([(job_id, case.trusted_case.case_id) for job_id, case in job_plan]),
            "job_count": len(job_plan),
            "parallelism": parallelism,
            "job_wall_seconds": job_wall_seconds,
        }
        if publication_sha256 is not None:
            if type(publication_sha256) is not str or SHA256.fullmatch(publication_sha256) is None:
                raise FixtureRunnerError('invalid training publication digest')
            manifest['publication_sha256'] = publication_sha256
        self._ledger = ledger
        self._run_id = run_id
        self._parallelism = parallelism
        self._job_wall_seconds = job_wall_seconds
        self._monotonic = monotonic
        self._last_sample = 0.0
        self._pending = deque(job_plan)
        self._active: dict[str, _ActiveFixture] = {}
        self._results: list[FixtureResult] = []
        self._lock = RLock()
        self._recovery_reason: str | None = None
        self._admission_reason: str | None = None
        self._checkpoint: str | None = None
        self._drain_expired = False

        view = ledger.create(run_id, manifest=manifest, token_limit=parallelism, step_limit=sum(steps),
                             max_jobs=parallelism, wall_seconds=run_wall_seconds)
        self._manifest_hash = view["manifest_hash"]
        ledger.preflight(run_id, expected_revision=view["revision"],
                         report_ref=f"synthetic-fixtures-{self._manifest_hash}", passed=True)

    @property
    def results(self) -> tuple[FixtureResult, ...]:
        """Return operator-only results from independently captured fixture state."""
        with self._lock:
            return tuple(self._results)

    def training_evidence(self) -> tuple[TrainingEvidence, ...]:
        evaluations = (result.evaluation for result in self.results if result.evaluation is not None)
        return release_training_evidence(evaluations)

    def training_summary(self) -> TrainingSummary:
        evidence = self.training_evidence()
        return TrainingSummary(len(evidence), sum(result.passed for result in evidence),
                               sum(result.score for result in evidence) / len(evidence) if evidence else None)

    def _time(self) -> float | None:
        try:
            now = self._monotonic()
        except Exception:
            return None
        if type(now) not in (int, float) or not self._last_sample <= now < 2**52:
            return None
        self._last_sample = now
        return now

    def _progress(self, view: dict) -> FixtureProgress:
        return FixtureProgress(view["state"], len(self._pending), view["active_or_unknown_jobs"],
                               self._recovery_reason or self._admission_reason)

    def _known_jobs(self) -> bool:
        jobs = self._ledger.jobs(self._run_id)
        active = {job["id"] for job in jobs if job["status"] == "ACTIVE"}
        return active == self._active.keys() and not any(job["status"] == "UNKNOWN" for job in jobs)

    def _settle(self, job_id: str, outcome: FixtureOutcome, evaluation: Evaluation | None = None) -> None:
        fixture = self._active[job_id]
        ledger_status = "CANCELLED" if outcome is FixtureOutcome.TIMED_OUT else outcome.name
        try:
            self._ledger.settle(self._run_id, job_id, outcome=ledger_status, cleanup_verified=True,
                                tokens=0, steps=fixture.steps)
        except Exception as exc:
            self._recovery_reason = "fixture settlement is uncertain"
            raise FixtureRunnerError(self._recovery_reason) from exc
        del self._active[job_id]
        self._results.append(FixtureResult(job_id, outcome, fixture.steps, evaluation, fixture.case.request.split))

    def _cancel_active(self) -> None:
        for job_id in tuple(self._active):
            self._settle(job_id, FixtureOutcome.CANCELLED)

    def _expire(self, job_id: str, state: str) -> None:
        self._drain_expired = self._drain_expired or state == "DRAINING"
        self._settle(job_id, FixtureOutcome.TIMED_OUT)

    def _admit(self, now: float) -> None:
        while self._pending and len(self._active) < self._parallelism:
            job_id, case = self._pending[0]
            try:
                view = self._ledger.reserve(self._run_id, job_id, tokens=1, steps=len(case._reference),
                                            wall_seconds=self._job_wall_seconds)
            except ControlError:
                if self._ledger.view(self._run_id)["state"] == "RUNNING":
                    self._admission_reason = "ledger refused a fixture reservation"
                return
            except Exception as exc:
                self._recovery_reason = "fixture reservation is uncertain"
                raise FixtureRunnerError(self._recovery_reason) from exc
            try:
                session = case.open_session()
            except Exception as exc:
                self._recovery_reason = "fixture reservation has no confirmed session"
                raise FixtureRunnerError(self._recovery_reason) from exc
            self._active[job_id] = _ActiveFixture(case, session, now + self._job_wall_seconds)
            self._pending.popleft()
            if not view["admission_open"]:
                return

    def _advance(self) -> None:
        for job_id, fixture in tuple(self._active.items()):
            before = self._ledger.view(self._run_id)
            if before["state"] not in ("RUNNING", "DRAINING"):
                return
            now = self._time()
            if now is None or not before["clock_reliable"]:
                self._admission_reason = "fixture clock cannot authorize further work"
                self._cancel_active()
                return
            if now >= fixture.deadline or job_id in before["expired_active_jobs"]:
                self._expire(job_id, before["state"])
                if self._drain_expired:
                    return
                continue

            action, value = fixture.case._reference[fixture.steps]
            fixture.steps += 1
            try:
                fixture.session.apply(action, value)
                evaluation = (fixture.case.evaluate(fixture.session)
                              if fixture.steps == len(fixture.case._reference) else None)
            except Exception:
                self._settle(job_id, FixtureOutcome.FAILED)
                continue

            after = self._ledger.view(self._run_id)
            if after["state"] not in ("RUNNING", "DRAINING"):
                return
            now = self._time()
            if now is None or not after["clock_reliable"]:
                self._admission_reason = "fixture clock cannot authorize further work"
                self._cancel_active()
                return
            if now >= fixture.deadline or job_id in after["expired_active_jobs"]:
                self._expire(job_id, after["state"])
                if self._drain_expired:
                    return
            elif evaluation is not None:
                outcome = (FixtureOutcome.FAILED if evaluation.verdict is Verdict.INVALID_OBSERVATION
                           else FixtureOutcome.COMPLETED)
                self._settle(job_id, outcome, evaluation)

    def _checkpoint_reference(self) -> str:
        payload = {"manifest": self._manifest_hash, "jobs": self._ledger.jobs(self._run_id),
                   "pending": [job_id for job_id, _ in self._pending]}
        return f"fixture-checkpoint-v1-{_digest(payload)}"

    def _reconcile_idle(self, view: dict) -> dict:
        state = view["state"]
        checkpoint = self._checkpoint_reference() if state in ("PAUSING", "DRAINING") else None
        try:
            if state in ("PAUSING", "DRAINING", "STOPPING"):
                view = self._ledger.acknowledge_idle(self._run_id, expected_revision=view["revision"],
                                                     supervisor_verified=True, checkpoint_ref=checkpoint)
                self._checkpoint = checkpoint
                if state == "STOPPING":
                    self._pending.clear()
                    self._admission_reason = None
            elif state == "RUNNING" and not self._pending:
                view = self._ledger.command(self._run_id, command_id="fixture-plan-completed",
                                            actor="fixture-supervisor", action="complete", confirmed=True,
                                            expected_revision=view["revision"], reason="fixture plan exhausted")
        except ControlError:
            changed = self._ledger.view(self._run_id)
            if changed["revision"] == view["revision"]:
                raise
            return changed
        return view

    def resume(self, *, command_id: str, actor: str, reason: str) -> FixtureProgress:
        """Resume the still-pending plan only after checking the ledger checkpoint."""
        with self._lock:
            return self._progress(self.resume_control(command_id=command_id, actor=actor, reason=reason))

    def resume_control(self, *, command_id: str, actor: str, reason: str,
                       expected_revision: int | None = None, confirmed: bool = False) -> dict:
        with self._lock:
            view = self._ledger.view(self._run_id)
            if expected_revision is not None and expected_revision != view['revision']:
                raise ControlError('stale revision')
            if (view["state"] != "PAUSED" or self._recovery_reason or self._active
                or not self._known_jobs() or self._time() is None or self._checkpoint is None
                or self._checkpoint != view["checkpoint_ref"]
                or self._checkpoint != self._checkpoint_reference()
            ):
                raise FixtureRunnerError("fixture checkpoint cannot be verified")
            view = self._ledger.command(self._run_id, command_id=command_id, actor=actor, action="resume",
                                        expected_revision=view["revision"], reason=reason, checkpoint_verified=True,
                                        confirmed=confirmed)
            self._checkpoint = None
            self._admission_reason = None
            return view

    def tick(self) -> FixtureProgress:
        """Admit at most one batch and advance at most one action per active slot."""
        with self._lock:
            view = self._ledger.view(self._run_id)
            if self._recovery_reason or not self._known_jobs():
                self._recovery_reason = self._recovery_reason or "ledger work requires independent reconciliation"
                return self._progress(view)
            state = view["state"]
            if state in ("PAUSING", "STOPPING"):
                self._cancel_active()
            elif state in ("RUNNING", "DRAINING") and not self._drain_expired:
                if self._checkpoint is not None:
                    self._admission_reason = "resume requires the fixture supervisor's checkpoint check"
                    return self._progress(view)
                now = self._time()
                if now is None or not view["clock_reliable"]:
                    self._admission_reason = "fixture clock cannot authorize further work"
                    self._cancel_active()
                else:
                    if state == "RUNNING" and self._admission_reason is None:
                        self._admit(now)
                    self._advance()
            view = self._ledger.view(self._run_id)
            if self._drain_expired and view["state"] == "DRAINING":
                try:
                    view = self._ledger.command(self._run_id, command_id="fixture-drain-deadline",
                                                actor="fixture-supervisor", action="stop", confirmed=True,
                                                expected_revision=view["revision"], reason="fixture drain deadline")
                except ControlError:
                    if self._ledger.view(self._run_id)["revision"] == view["revision"]:
                        raise
                    return self._progress(self._ledger.view(self._run_id))
                self._cancel_active()
                view = self._ledger.view(self._run_id)
            if not self._active and not view["active_or_unknown_jobs"]:
                view = self._reconcile_idle(view)
            return self._progress(view)
