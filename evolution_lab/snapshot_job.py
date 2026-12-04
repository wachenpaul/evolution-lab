"""One ledger-admitted snapshot export from a reviewed fixture image.

The trusted caller binds the job to its recorded preflight, image and run
manifest. The worker receives fixture input only. Snapshot verification,
publication and cleanup accounting remain on the trusted side.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
import hashlib
import json
import re
from threading import Event
import time

from .archive import ActivityArchive, ActivityDraft, ActivityKind, ArchiveError
from .artifacts import ArtifactInfo, ArtifactKind
from .control import ControlLedger
from .evaluation import Check, Evaluation, PublicTask, Split, TrustedCase, Verdict, verify
from .run_manifest import RunManifest
from .sandbox import FixtureRequest, PinnedSandboxImage, SandboxPlan
from .sandbox_lifecycle import FixtureBackend, FixtureHostApproval, FixtureLifecycleOutcome, execute_fixture
from .snapshot import SnapshotError
from .snapshot_archive import read_snapshot_archive


_JOB_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')


class SnapshotJobOutcome(str, Enum):
    VERIFIED = 'verified'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
    RECOVERY_REQUIRED = 'recovery_required'
    ARCHIVE_ERROR = 'archive_error'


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


class _WorkerCancellation(Event):
    def __init__(self, ledger: ControlLedger, run_id: str, job_id: str, signal: Event | None):
        super().__init__()
        self._ledger = ledger
        self._run_id = run_id
        self._job_id = job_id
        self._signal = signal
        self._next_probe = 0.0

    def is_set(self) -> bool:
        if super().is_set() or (self._signal is not None and self._signal.is_set()):
            return True
        now = time.monotonic()
        if now >= self._next_probe:
            self._next_probe = now + .05
            if not self._ledger.worker_may_continue(self._run_id, self._job_id):
                self.set()
                return True
        return False


def execute_snapshot_job(ledger: ControlLedger, run_id: str, manifest: RunManifest, job: SnapshotJob,
                         approval: FixtureHostApproval, backend: FixtureBackend, *,
                         archive: ActivityArchive | None = None, cancellation: Event | None = None) -> SnapshotJobResult:
    """Reserve one fixture, require known cleanup, and verify its output independently."""
    if type(manifest) is not RunManifest or type(job) is not SnapshotJob or type(approval) is not FixtureHostApproval:
        raise ValueError('typed run manifest, job and trusted host approval required')
    if cancellation is not None and not isinstance(cancellation, Event):
        raise ValueError('invalid fixture cancellation event')
    run = ledger.view(run_id)
    if (run['manifest'] != asdict(manifest)
            or run['preflight_ref'] != approval.preflight_report_sha256
            or manifest.policy_sha256 != approval.host_policy_sha256
            or manifest.benchmark_suite_sha256 != job.fingerprint(approval.image)):
        raise ValueError('snapshot fixture does not match the recorded run and host approval')

    case = TrustedCase(job.job_id, job.split, PublicTask('Export the reviewed snapshot.'),
                       (Check('snapshot identity', 'sha256', manifest.candidate_sha256),))
    ledger.reserve(run_id, job.job_id, tokens=1, steps=1, wall_seconds=job.wall_seconds)
    worker_cancel = _WorkerCancellation(ledger, run_id, job.job_id, cancellation)
    try:
        fixture = execute_fixture(backend, approval, job.request, deadline=time.monotonic() + job.wall_seconds,
                                  cancellation=worker_cancel)
    except BaseException:
        ledger.mark_worker_uncertain(run_id, job.job_id)
        raise
    if not fixture.cleanup_confirmed:
        ledger.mark_worker_uncertain(run_id, job.job_id, worker_ref=fixture.container_id)
        return SnapshotJobResult(SnapshotJobOutcome.RECOVERY_REQUIRED)

    state = ledger.view(run_id)['state']
    if (fixture.outcome in (FixtureLifecycleOutcome.CANCELLED, FixtureLifecycleOutcome.TIMED_OUT)
            or state not in ('RUNNING', 'DRAINING') or worker_cancel.is_set()):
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
