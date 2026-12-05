"""One ledger-admitted snapshot export from a reviewed fixture image.

The trusted caller binds the job to its recorded preflight, image and run
manifest. The worker receives fixture input only. Snapshot verification,
publication and cleanup accounting remain on the trusted side.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import re
from threading import Event

from .archive import ActivityArchive, ActivityDraft, ActivityKind, ArchiveError
from .artifacts import ArtifactInfo, ArtifactKind
from .control import ControlLedger
from .evaluation import Check, Evaluation, PublicTask, Split, TrustedCase, Verdict, verify
from .ledger_fixture import FixtureAdmissionError, run_ledger_fixture
from .publishers import RunTelemetry, publish_job_event
from .run_manifest import RunManifest
from .sandbox import FixtureRequest, PinnedSandboxImage, SandboxPlan
from .sandbox_lifecycle import FixtureBackend, FixtureHostApproval, FixtureLifecycleOutcome
from .snapshot import SnapshotError
from .snapshot_archive import read_snapshot_archive


_JOB_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')


class SnapshotJobOutcome(str, Enum):
    VERIFIED = 'verified'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
    RECOVERY_REQUIRED = 'recovery_required'
    ARCHIVE_ERROR = 'archive_error'
    ADMISSION_CLOSED = 'admission_closed'


@dataclass(frozen=True, slots=True)
class SnapshotJob:
    job_id: str
    request: FixtureRequest
    split: Split
    wall_seconds: int

    def __post_init__(self):
        if (type(self.job_id) is not str or _JOB_ID.fullmatch(self.job_id) is None
                or type(self.request) is not FixtureRequest or type(self.split) is not Split
                or type(self.wall_seconds) is not int or not 1 <= self.wall_seconds <= SandboxPlan.wall_seconds):
            raise ValueError('invalid snapshot fixture job')

    def fingerprint(self, image: PinnedSandboxImage) -> str:
        if type(image) is not PinnedSandboxImage:
            raise ValueError('snapshot fixture requires a pinned image')
        descriptor = [1, self.job_id, self.request.stdin.decode('utf-8'), self.split.value,
                      self.wall_seconds, image.image_id]
        return hashlib.sha256(json.dumps(descriptor, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class SnapshotJobResult:
    outcome: SnapshotJobOutcome
    evaluation: Evaluation | None = None


@dataclass(frozen=True, slots=True)
class SnapshotBatch:
    """An explicit, immutable list of independent fixture exports."""

    jobs: tuple[SnapshotJob, ...]
    slots: int

    def __post_init__(self):
        if (type(self.jobs) is not tuple or not 1 <= len(self.jobs) <= 8 or type(self.slots) is not int
                or not 1 <= self.slots <= min(4, len(self.jobs)) or any(type(job) is not SnapshotJob for job in self.jobs)
                or len({job.job_id for job in self.jobs}) != len(self.jobs)
                or any(job.split is not Split.TRAIN for job in self.jobs)):
            raise ValueError('snapshot batch requires distinct bounded training jobs and reviewed slots')

    def fingerprint(self, image: PinnedSandboxImage) -> str:
        descriptor = [1, 'snapshot-batch', self.slots, [job.fingerprint(image) for job in self.jobs]]
        return hashlib.sha256(json.dumps(descriptor, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class SnapshotBatchResult:
    outcomes: tuple[tuple[str, SnapshotJobOutcome], ...]

    @property
    def outcome(self) -> SnapshotJobOutcome:
        values = {outcome for _, outcome in self.outcomes}
        for outcome in (SnapshotJobOutcome.RECOVERY_REQUIRED, SnapshotJobOutcome.ARCHIVE_ERROR, SnapshotJobOutcome.FAILED,
                        SnapshotJobOutcome.CANCELLED, SnapshotJobOutcome.ADMISSION_CLOSED):
            if outcome in values:
                return outcome
        return SnapshotJobOutcome.VERIFIED


def execute_snapshot_job(ledger: ControlLedger, run_id: str, manifest: RunManifest, job: SnapshotJob,
                         approval: FixtureHostApproval, backend: FixtureBackend, *,
                         archive: ActivityArchive | None = None, cancellation: Event | None = None,
                         batch: SnapshotBatch | None = None, telemetry: RunTelemetry | None = None) -> SnapshotJobResult:
    """Reserve one fixture, require known cleanup, and verify its output independently."""
    if type(manifest) is not RunManifest or type(job) is not SnapshotJob or type(approval) is not FixtureHostApproval:
        raise ValueError('typed run manifest, job and trusted host approval required')
    if batch is not None and (type(batch) is not SnapshotBatch or job not in batch.jobs or batch.slots != manifest.budget.max_jobs):
        raise ValueError('snapshot job is not part of the approved batch')
    fingerprint = batch.fingerprint(approval.image) if batch is not None else job.fingerprint(approval.image)
    case = TrustedCase(job.job_id, job.split, PublicTask('Export the reviewed snapshot.'),
                       (Check('snapshot identity', 'sha256', manifest.candidate_sha256),))
    fixture = run_ledger_fixture(ledger, run_id, manifest, approval, backend, job.request, job_id=job.job_id,
                                 fingerprint=fingerprint, wall_seconds=job.wall_seconds,
                                 steps=1, cancellation=cancellation, archive=archive, split=job.split)
    if not fixture.cleanup_confirmed:
        return SnapshotJobResult(SnapshotJobOutcome.RECOVERY_REQUIRED)
    if fixture.outcome is FixtureLifecycleOutcome.CANCELLED:
        publish_job_event(archive, run_id, job.job_id, job.split, ActivityKind.JOB_CANCELLED)
        ledger.settle(run_id, job.job_id, outcome='CANCELLED', tokens=0, steps=1, cleanup_verified=True)
        return SnapshotJobResult(SnapshotJobOutcome.CANCELLED)

    observed = None
    if fixture.outcome is FixtureLifecycleOutcome.EXITED and fixture.output is not None:
        try:
            snapshot = read_snapshot_archive(fixture.output)
        except SnapshotError:
            pass
        else:
            observed = {'sha256': snapshot.identity.sha256}
    evaluation = verify(case, observed_state=observed)
    outcome = SnapshotJobOutcome.VERIFIED if evaluation.verdict is Verdict.PASS else SnapshotJobOutcome.FAILED
    if telemetry is not None:
        telemetry.record_verification(job.job_id, job.split, evaluation.verdict)

    if archive is not None:
        try:
            if outcome is SnapshotJobOutcome.VERIFIED:
                archive.append(ActivityDraft(run_id, ActivityKind.ARTIFACT, job_id=job.job_id, split=job.split),
                               payload=fixture.output, artifact=ArtifactInfo('candidate.tar', ArtifactKind.SNAPSHOT))
            event = ActivityKind.JOB_FINISHED if outcome is SnapshotJobOutcome.VERIFIED else ActivityKind.JOB_FAILED
            archive.append(ActivityDraft(run_id, event, job_id=job.job_id, split=job.split))
        except (ArchiveError, ValueError):
            outcome = SnapshotJobOutcome.ARCHIVE_ERROR

    job_status = 'COMPLETED' if outcome is SnapshotJobOutcome.VERIFIED else 'FAILED'
    ledger.settle(run_id, job.job_id, outcome=job_status, tokens=0, steps=1, cleanup_verified=True)
    return SnapshotJobResult(outcome, evaluation)


def execute_snapshot_batch(ledger: ControlLedger, run_id: str, manifest: RunManifest, batch: SnapshotBatch,
                           approval: FixtureHostApproval, backend: FixtureBackend, *,
                           archive: ActivityArchive | None = None, cancellation: Event | None = None,
                           telemetry: RunTelemetry | None = None) -> SnapshotBatchResult:
    """Dispatch finitely many predeclared jobs with transactional per-worker admission."""
    if (type(batch) is not SnapshotBatch or type(manifest) is not RunManifest or type(approval) is not FixtureHostApproval
            or manifest.budget.max_jobs != batch.slots or manifest.budget.step_limit != len(batch.jobs)
            or manifest.budget.token_limit < batch.slots or manifest.benchmark_suite_sha256 != batch.fingerprint(approval.image)):
        raise ValueError('snapshot batch must exactly match reviewed job, step and image pins')

    for job in batch.jobs:
        publish_job_event(archive, run_id, job.job_id, job.split, ActivityKind.JOB_QUEUED)

    def work(job: SnapshotJob) -> tuple[str, SnapshotJobOutcome]:
        try:
            result = execute_snapshot_job(ledger, run_id, manifest, job, approval, backend, archive=archive,
                                          cancellation=cancellation, batch=batch, telemetry=telemetry)
        except FixtureAdmissionError:
            publish_job_event(archive, run_id, job.job_id, job.split, ActivityKind.JOB_CANCELLED,
                              {'outcome': SnapshotJobOutcome.ADMISSION_CLOSED.value})
            return job.job_id, SnapshotJobOutcome.ADMISSION_CLOSED
        return job.job_id, result.outcome

    with ThreadPoolExecutor(max_workers=batch.slots, thread_name_prefix='snapshot-fixture') as pool:
        return SnapshotBatchResult(tuple(pool.map(work, batch.jobs)))
