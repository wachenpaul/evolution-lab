"""Schedule candidate workers on host workspaces and capture their agent/ tree.

Every job starts from the same reviewed parent snapshot, which the run manifest
pins as its candidate. The worker edits ``agent/`` in its bind-mounted ``/work``.
The trusted supervisor captures the tree only after Docker has confirmed the
worker's exit and container removal. The resulting child snapshot is evidence
for later paired evaluation and human review, never an automatic promotion.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import difflib
from enum import Enum
import hashlib
import json
import re
from threading import Event

from .archive import ActivityArchive, ActivityDraft, ActivityKind, ArchiveError
from .artifacts import ArtifactInfo, ArtifactKind
from .candidate_workspace import WorkspaceError, WorkspaceRoot
from .control import ControlLedger
from .evaluation import Split
from .ledger_fixture import FixtureAdmissionError, run_ledger_fixture
from .publishers import publish_job_event
from .run_manifest import RunManifest
from .sandbox import FixtureRequest, PinnedSandboxImage, SandboxPlan
from .sandbox_lifecycle import FixtureBackend, FixtureHostApproval, FixtureLifecycleOutcome
from .snapshot import SnapshotError
from .snapshot_archive import SnapshotArchive, read_snapshot_archive


_JOB_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
MAX_DIFF_BYTES = None  # optional preview cap; None means the full diff
MAX_BATCH_JOBS = 8
MAX_BATCH_SLOTS = 4


class CandidateOutcome(str, Enum):
    CAPTURED = 'captured'
    UNCHANGED = 'unchanged'
    INVALID_WORKSPACE = 'invalid_workspace'
    WORKER_FAILED = 'worker_failed'
    CANCELLED = 'cancelled'
    RECOVERY_REQUIRED = 'recovery_required'
    WORKSPACE_UNAVAILABLE = 'workspace_unavailable'
    ARCHIVE_ERROR = 'archive_error'
    ADMISSION_CLOSED = 'admission_closed'


_SUCCESS = frozenset({CandidateOutcome.CAPTURED, CandidateOutcome.UNCHANGED})


@dataclass(frozen=True, slots=True)
class CandidateJob:
    job_id: str
    parent: SnapshotArchive = field(repr=False)
    request: FixtureRequest = field(repr=False)
    wall_seconds: int

    def __post_init__(self):
        if (type(self.job_id) is not str or _JOB_ID.fullmatch(self.job_id) is None
                or type(self.parent) is not SnapshotArchive or type(self.request) is not FixtureRequest
                or type(self.wall_seconds) is not int or not 1 <= self.wall_seconds <= SandboxPlan.wall_seconds):
            raise ValueError('invalid candidate workspace job')

    def fingerprint(self, image: PinnedSandboxImage) -> str:
        if type(image) is not PinnedSandboxImage:
            raise ValueError('candidate job requires a pinned image')
        descriptor = [1, 'candidate-workspace', self.job_id, self.parent.identity.sha256,
                      self.request.stdin.decode('utf-8'), Split.TRAIN.value, self.wall_seconds, image.image_id]
        return hashlib.sha256(json.dumps(descriptor, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class CandidateBatch:
    """An explicit list of training jobs that all start from one reviewed parent."""

    jobs: tuple[CandidateJob, ...]
    slots: int

    def __post_init__(self):
        if (type(self.jobs) is not tuple or not 1 <= len(self.jobs) <= MAX_BATCH_JOBS
                or any(type(job) is not CandidateJob for job in self.jobs)
                or type(self.slots) is not int or not 1 <= self.slots <= min(MAX_BATCH_SLOTS, len(self.jobs))
                or len({job.job_id for job in self.jobs}) != len(self.jobs)
                or len({job.parent.identity.sha256 for job in self.jobs}) != 1):
            raise ValueError('candidate batch requires distinct bounded jobs from one parent and reviewed slots')

    @property
    def parent_sha256(self) -> str:
        return self.jobs[0].parent.identity.sha256

    def fingerprint(self, image: PinnedSandboxImage) -> str:
        descriptor = [1, 'candidate-batch', self.slots, [job.fingerprint(image) for job in self.jobs]]
        return hashlib.sha256(json.dumps(descriptor, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class CandidateJobResult:
    outcome: CandidateOutcome
    child: SnapshotArchive | None = field(default=None, repr=False)
    workspace_removed: bool = True


@dataclass(frozen=True, slots=True)
class CandidateBatchResult:
    results: tuple[tuple[str, CandidateJobResult], ...]

    @property
    def outcome(self) -> CandidateOutcome:
        values = {result.outcome for _, result in self.results}
        for outcome in (CandidateOutcome.RECOVERY_REQUIRED, CandidateOutcome.ARCHIVE_ERROR,
                        CandidateOutcome.WORKSPACE_UNAVAILABLE, CandidateOutcome.INVALID_WORKSPACE,
                        CandidateOutcome.WORKER_FAILED, CandidateOutcome.CANCELLED, CandidateOutcome.ADMISSION_CLOSED):
            if outcome in values:
                return outcome
        return CandidateOutcome.CAPTURED if CandidateOutcome.CAPTURED in values else CandidateOutcome.UNCHANGED


def workspace_changes(parent: SnapshotArchive, child: SnapshotArchive) -> dict:
    """Paths added, removed and modified between two verified snapshots."""
    before = {item.path: (item.kind, item.sha256) for item in parent.identity.files}
    after = {item.path: (item.kind, item.sha256) for item in child.identity.files}
    return {'added': sorted(after.keys() - before.keys()), 'removed': sorted(before.keys() - after.keys()),
            'modified': sorted(path for path in before.keys() & after.keys() if before[path] != after[path])}


def workspace_diff(parent: SnapshotArchive, child: SnapshotArchive) -> bytes:
    """A bounded unified diff of the snapshots, with binary files summarized."""
    def entries(snapshot: SnapshotArchive) -> dict:
        found = dict(snapshot.files)
        found.update((path, f'symbolic link -> {target}\n'.encode('utf-8')) for path, target in snapshot.links)
        return found

    before, after = entries(parent), entries(child)
    chunks = []
    size = 0
    for path in sorted(before.keys() | after.keys()):
        old, new = before.get(path), after.get(path)
        if old == new:
            continue
        try:
            old_text = [] if old is None else old.decode('utf-8').splitlines(keepends=True)
            new_text = [] if new is None else new.decode('utf-8').splitlines(keepends=True)
            if any('\x00' in line for line in old_text + new_text):
                raise UnicodeDecodeError('utf-8', b'', 0, 1, 'NUL byte')
        except UnicodeDecodeError:
            chunk = f'Binary files a/{path} and b/{path} differ\n'
        else:
            lines = difflib.unified_diff(old_text, new_text, '/dev/null' if old is None else f'a/{path}',
                                         '/dev/null' if new is None else f'b/{path}')
            chunk = ''.join(line if line.endswith('\n') else line + '\n\\ No newline at end of file\n'
                            for line in lines)
        encoded = chunk.encode('utf-8')
        if MAX_DIFF_BYTES is not None and size + len(encoded) > MAX_DIFF_BYTES:
            chunks.append(b'... diff truncated at the archive preview limit\n')
            break
        chunks.append(encoded)
        size += len(encoded)
    return b''.join(chunks)


def _publish(archive: ActivityArchive, run_id: str, job: CandidateJob, outcome: CandidateOutcome,
             child: SnapshotArchive | None, captured: bytes | None, skipped: list[str] | None = None) -> None:
    scope = {'job_id': job.job_id, 'split': Split.TRAIN}
    report = {'schema_version': 1, 'job_id': job.job_id, 'outcome': outcome.value,
              'parent_sha256': job.parent.identity.sha256,
              'child_sha256': None if child is None else child.identity.sha256}
    if child is not None:
        report['changes'] = workspace_changes(job.parent, child)
    if skipped:
        report['skipped'] = skipped
    if outcome is CandidateOutcome.CAPTURED:
        archive.append(ActivityDraft(run_id, ActivityKind.ARTIFACT, **scope), payload=captured,
                       artifact=ArtifactInfo('candidate.tar', ArtifactKind.SNAPSHOT))
        diff = workspace_diff(job.parent, child)
        if diff:
            archive.append(ActivityDraft(run_id, ActivityKind.DIFF, **scope), payload=diff,
                           artifact=ArtifactInfo('workspace.diff', ArtifactKind.DIFF))
    archive.append(ActivityDraft(run_id, ActivityKind.ARTIFACT, **scope),
                   payload=json.dumps(report, sort_keys=True, indent=2).encode(),
                   artifact=ArtifactInfo('workspace-report.json', ArtifactKind.TEXT))
    terminal = {CandidateOutcome.CANCELLED: ActivityKind.JOB_CANCELLED}.get(
        outcome, ActivityKind.JOB_FINISHED if outcome in _SUCCESS else ActivityKind.JOB_FAILED)
    archive.append(ActivityDraft(run_id, terminal, **scope))


def execute_candidate_job(ledger: ControlLedger, run_id: str, manifest: RunManifest, job: CandidateJob,
                          approval: FixtureHostApproval, backend: FixtureBackend, workspaces: WorkspaceRoot, *,
                          archive: ActivityArchive | None = None, cancellation: Event | None = None,
                          batch: CandidateBatch | None = None) -> CandidateJobResult:
    """Prepare, run and capture one candidate workspace under ledger admission."""
    if (type(manifest) is not RunManifest or type(job) is not CandidateJob or type(approval) is not FixtureHostApproval
            or type(workspaces) is not WorkspaceRoot):
        raise ValueError('typed run manifest, job, workspace root and trusted host approval required')
    if batch is not None and (type(batch) is not CandidateBatch or job not in batch.jobs
                              or batch.slots != manifest.budget.max_jobs):
        raise ValueError('candidate job is not part of the approved batch')
    if manifest.candidate_sha256 != job.parent.identity.sha256:
        raise ValueError('candidate job parent differs from the run manifest candidate')
    fingerprint = batch.fingerprint(approval.image) if batch is not None else job.fingerprint(approval.image)

    try:
        workspace = workspaces.prepare(job.job_id, job.parent.files, links=job.parent.links,
                                       executable=job.parent.executable)
    except WorkspaceError:
        return CandidateJobResult(CandidateOutcome.WORKSPACE_UNAVAILABLE, workspace_removed=False)
    try:
        fixture = run_ledger_fixture(ledger, run_id, manifest, approval, backend, job.request, job_id=job.job_id,
                                     fingerprint=fingerprint, wall_seconds=job.wall_seconds, steps=1,
                                     cancellation=cancellation, workspace=workspace.mount, archive=archive)
    except FixtureAdmissionError:
        workspaces.discard(workspace)
        raise
    except BaseException:
        # A worker may still hold the bind mount: keep the files for reconciliation.
        workspace.close()
        raise
    if not fixture.cleanup_confirmed:
        workspace.close()
        return CandidateJobResult(CandidateOutcome.RECOVERY_REQUIRED, workspace_removed=False)

    child = captured = None
    skipped: list[str] = []
    if fixture.outcome is FixtureLifecycleOutcome.CANCELLED:
        outcome = CandidateOutcome.CANCELLED
    elif fixture.outcome is not FixtureLifecycleOutcome.EXITED:
        outcome = CandidateOutcome.WORKER_FAILED
    else:
        try:
            captured = workspaces.capture(workspace, skipped=skipped)
            child = read_snapshot_archive(captured)
        except (SnapshotError, WorkspaceError):
            outcome, captured, child = CandidateOutcome.INVALID_WORKSPACE, None, None
        else:
            changed = child.identity.sha256 != job.parent.identity.sha256
            outcome = CandidateOutcome.CAPTURED if changed else CandidateOutcome.UNCHANGED
    removed = workspaces.discard(workspace)

    if archive is not None:
        try:
            _publish(archive, run_id, job, outcome, child, captured, skipped)
        except (ArchiveError, ValueError):
            outcome = CandidateOutcome.ARCHIVE_ERROR
    status = ('CANCELLED' if outcome is CandidateOutcome.CANCELLED
              else 'COMPLETED' if outcome in _SUCCESS else 'FAILED')
    ledger.settle(run_id, job.job_id, outcome=status, tokens=0, steps=1, cleanup_verified=True)
    return CandidateJobResult(outcome, child, removed)


def execute_candidate_batch(ledger: ControlLedger, run_id: str, manifest: RunManifest, batch: CandidateBatch,
                            approval: FixtureHostApproval, backend: FixtureBackend, workspaces: WorkspaceRoot, *,
                            archive: ActivityArchive | None = None,
                            cancellation: Event | None = None) -> CandidateBatchResult:
    """Dispatch predeclared candidate jobs with transactional per-worker admission."""
    if (type(batch) is not CandidateBatch or type(manifest) is not RunManifest
            or type(approval) is not FixtureHostApproval or manifest.budget.max_jobs != batch.slots
            or manifest.budget.step_limit != len(batch.jobs) or manifest.budget.token_limit < batch.slots
            or manifest.candidate_sha256 != batch.parent_sha256
            or manifest.benchmark_suite_sha256 != batch.fingerprint(approval.image)):
        raise ValueError('candidate batch must exactly match the reviewed parent, job, step and image pins')

    for job in batch.jobs:
        publish_job_event(archive, run_id, job.job_id, Split.TRAIN, ActivityKind.JOB_QUEUED)

    def work(job: CandidateJob) -> tuple[str, CandidateJobResult]:
        try:
            return job.job_id, execute_candidate_job(ledger, run_id, manifest, job, approval, backend, workspaces,
                                                     archive=archive, cancellation=cancellation, batch=batch)
        except FixtureAdmissionError:
            publish_job_event(archive, run_id, job.job_id, Split.TRAIN, ActivityKind.JOB_CANCELLED,
                              {'outcome': CandidateOutcome.ADMISSION_CLOSED.value})
            return job.job_id, CandidateJobResult(CandidateOutcome.ADMISSION_CLOSED)

    with ThreadPoolExecutor(max_workers=batch.slots, thread_name_prefix='candidate-worker') as pool:
        return CandidateBatchResult(tuple(pool.map(work, batch.jobs)))
