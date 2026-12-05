"""Run one approved coding job and score the challenge on the trusted side."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import hashlib
import json
from threading import Event

from .archive import ActivityArchive, ActivityDraft, ActivityKind, ArchiveError
from .artifacts import ArtifactInfo, ArtifactKind
from .benchmarks import Difficulty, Family
from .coding_fixtures import CodingCase, generate_coding_case
from .control import ControlLedger
from .evaluation import Evaluation, Split, Verdict
from .ledger_fixture import run_ledger_fixture
from .publishers import RunTelemetry, publish_job_event
from .run_manifest import SHA256, RunManifest
from .sandbox import FixtureRequest, PinnedSandboxImage
from .sandbox_lifecycle import FixtureBackend, FixtureHostApproval, FixtureLifecycleOutcome


_FRAME = 'coding-fixture-v1'
_WALL = 10
FAMILIES = (Family.NORMALIZE_TAGS.value, Family.INVOICE_CALCULATOR.value)


@dataclass(frozen=True, slots=True)
class CodingJob:
    case: CodingCase = field(repr=False)
    candidate_sha256: str

    def __post_init__(self):
        if (type(self.case) is not CodingCase or type(self.candidate_sha256) is not str
                or SHA256.fullmatch(self.candidate_sha256) is None):
            raise ValueError('coding job requires an independent case and a pinned candidate')

    @property
    def job_id(self) -> str:
        return self.case.trusted_case.case_id

    @property
    def request(self) -> FixtureRequest:
        return FixtureRequest(_FRAME, (('challenge', self.case.shard().decode('ascii')),), coding_source_sha256=self.candidate_sha256)

    def fingerprint(self, image: PinnedSandboxImage) -> str:
        data = [_FRAME, self.case.sha256, self.case.trusted_case.split.value, _WALL, image.image_id]
        return hashlib.sha256(json.dumps(data, separators=(',', ':')).encode()).hexdigest()


class CodingOutcome(str, Enum):
    VERIFIED = 'verified'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
    RECOVERY_REQUIRED = 'recovery_required'
    ARCHIVE_ERROR = 'archive_error'


@dataclass(frozen=True, slots=True)
class CodingJobResult:
    outcome: CodingOutcome
    evaluation: Evaluation | None = None


def execute_coding_job(ledger: ControlLedger, run_id: str, manifest: RunManifest, job: CodingJob,
                       approval: FixtureHostApproval, backend: FixtureBackend, *,
                       archive: ActivityArchive | None = None, cancellation: Event | None = None,
                       telemetry: RunTelemetry | None = None) -> CodingJobResult:
    if (type(manifest) is not RunManifest or type(job) is not CodingJob or type(approval) is not FixtureHostApproval
            or manifest.candidate_sha256 != job.candidate_sha256):
        raise ValueError('coding job requires a manifest pinned to this candidate')
    fixture = run_ledger_fixture(ledger, run_id, manifest, approval, backend, job.request, job_id=job.job_id,
                                 fingerprint=job.fingerprint(approval.image), wall_seconds=_WALL, steps=1,
                                 cancellation=cancellation, archive=archive, split=job.case.trusted_case.split)
    if not fixture.cleanup_confirmed:
        return CodingJobResult(CodingOutcome.RECOVERY_REQUIRED)
    if fixture.outcome is FixtureLifecycleOutcome.CANCELLED:
        publish_job_event(archive, run_id, job.job_id, job.case.trusted_case.split, ActivityKind.JOB_CANCELLED)
        ledger.settle(run_id, job.job_id, outcome='CANCELLED', tokens=0, steps=1, cleanup_verified=True)
        return CodingJobResult(CodingOutcome.CANCELLED)

    evaluation = job.case.evaluate(fixture.output)
    good = evaluation.verdict is Verdict.PASS
    if telemetry is not None:
        telemetry.record_verification(job.job_id, job.case.trusted_case.split, evaluation.verdict)
    outcome = CodingOutcome.VERIFIED if good else CodingOutcome.FAILED
    if archive is not None:
        scope = {'job_id': job.job_id, 'split': job.case.trusted_case.split}
        report = {'schema_version': 1, 'candidate_sha256': job.candidate_sha256, 'case_sha256': job.case.sha256,
                  'manifest_sha256': manifest.sha256, 'image_id': approval.image.image_id, 'verdict': evaluation.verdict.value,
                  'score': evaluation.score, 'transport': fixture.outcome.value}
        try:
            archive.append(ActivityDraft(run_id, ActivityKind.ARTIFACT, **scope), payload=json.dumps(report, sort_keys=True).encode(),
                           artifact=ArtifactInfo('coding-report.json', ArtifactKind.TEXT))
            archive.append(ActivityDraft(run_id, ActivityKind.JOB_FINISHED if good else ActivityKind.JOB_FAILED, **scope))
        except (ArchiveError, ValueError):
            outcome = CodingOutcome.ARCHIVE_ERROR
    ledger.settle(run_id, job.job_id, outcome='COMPLETED' if outcome is CodingOutcome.VERIFIED else 'FAILED',
                  tokens=0, steps=1, cleanup_verified=True)
    return CodingJobResult(outcome, evaluation)


def training_coding_job(family: str, candidate_sha256: str | None = None) -> CodingJob:
    from .coding_image import reference_source_sha256

    case = generate_coding_case(Family(family), Difficulty.L3, 42, Split.TRAIN)
    return CodingJob(case, reference_source_sha256() if candidate_sha256 is None else candidate_sha256)


def coding_spec(job: CodingJob, image: PinnedSandboxImage) -> dict:
    return {'schema_version': 1, 'job_id': job.job_id, 'candidate_sha256': job.candidate_sha256,
            'image_id': image.image_id, 'benchmark_suite_sha256': job.fingerprint(image), 'job_wall_seconds': _WALL, 'steps': 1}
