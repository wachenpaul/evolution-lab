"""Evaluate bounded declarative skills and tools in a pinned fixture container."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum
import hashlib
import json
from pathlib import Path
from threading import Event

from .archive import ActivityArchive, ActivityDraft, ActivityKind, ArchiveError
from .artifacts import ArtifactInfo, ArtifactKind
from .capabilities import CapabilityKey, CapabilityKind
from .control import ControlLedger
from .evaluation import Check, Evaluation, PublicTask, Split, TrustedCase, Verdict, verify
from .evidence import Trial, TrialKey
from .fixture_image import FIXTURE_SOURCES, build_static_fixture_context
from .ledger_fixture import run_ledger_fixture
from .publishers import RunTelemetry, publish_job_event
from .run_manifest import RunManifest
from .sandbox import FixtureRequest, PinnedSandboxImage
from .sandbox_lifecycle import FixtureBackend, FixtureHostApproval, FixtureLifecycleOutcome


_FRAME_ID = 'capability-pilot-v1'
_MAX_TEXT = 160
_MAX_CASES = 12
_WALL_SECONDS = 10
PILOT_NAMES = ('trim-tool', 'normalize-skill')


def _encoded(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


def _sha(value: object) -> str:
    return hashlib.sha256(_encoded(value)).hexdigest()


def _text(value: object) -> bool:
    return type(value) is str and len(value) <= _MAX_TEXT and all(c == '\t' or ' ' <= c <= '~' for c in value)


class Operation(IntEnum):
    TRIM = 1
    LOWER = 2
    COLLAPSE = 3
    UNDERSCORES = 4


@dataclass(frozen=True, slots=True)
class CapabilityProgram:
    key: CapabilityKey
    kind: CapabilityKind
    operations: tuple[Operation, ...]

    def __post_init__(self):
        if (type(self.key) is not CapabilityKey or type(self.kind) is not CapabilityKind
                or self.kind not in (CapabilityKind.SKILL, CapabilityKind.TOOL) or type(self.operations) is not tuple
                or not 1 <= len(self.operations) <= 8 or any(type(operation) is not Operation for operation in self.operations)
                or self.kind is CapabilityKind.TOOL and len(self.operations) != 1):
            raise ValueError('capability programs require a versioned skill or tool and allowlisted operations')

    @property
    def sha256(self) -> str:
        return _sha([1, self.key.name, self.key.version, self.kind.value, self.operations])


@dataclass(frozen=True, slots=True)
class CapabilityPilot:
    program: CapabilityProgram
    cases: tuple[tuple[str, str], ...] = field(repr=False)

    def __post_init__(self):
        if (type(self.program) is not CapabilityProgram or type(self.cases) is not tuple or not 2 <= len(self.cases) <= _MAX_CASES
                or any(type(case) is not tuple or len(case) != 2 or not all(_text(value) for value in case) for case in self.cases)
                or len({value for value, _ in self.cases}) != len(self.cases)):
            raise ValueError('capability pilot requires distinct bounded test cases')

    @property
    def job_id(self) -> str:
        return self.program.key.name

    @property
    def steps(self) -> int:
        return len(self.cases) * len(self.program.operations)

    @property
    def tests_sha256(self) -> str:
        return _sha([1, self.cases])

    @property
    def request(self) -> FixtureRequest:
        packet = bytearray((len(self.program.operations), *self.program.operations, len(self.cases)))
        for value, _ in self.cases:
            packet.extend(bytes((len(value),)) + value.encode('ascii'))
        return FixtureRequest(_FRAME_ID, (('packet', packet.hex()),))

    def fingerprint(self, image: PinnedSandboxImage) -> str:
        if type(image) is not PinnedSandboxImage:
            raise ValueError('capability pilot requires a pinned fixture image')
        return _sha([_FRAME_ID, self.program.key.name, self.tests_sha256, self.steps, _WALL_SECONDS, image.image_id])

    def trial_keys(self) -> tuple[TrialKey, ...]:
        return tuple(TrialKey(f'{self.job_id}-case-{index:02}', 'capability', self.tests_sha256, None, 0)
                     for index in range(1, len(self.cases) + 1))

    def evaluate(self, output: bytes | None) -> Evaluation:
        checks = tuple(Check(f'case-{i}', f'case-{i}', expected) for i, (_, expected) in enumerate(self.cases, 1))
        case = TrustedCase(self.job_id, Split.TRAIN, PublicTask('Evaluate the bounded capability.'), checks)
        values = _decode(output, len(checks))
        observed = {check.field: value for check, value in zip(checks, values)} if values is not None else None
        return verify(case, observed_state=observed)


def _decode(output: bytes | None, count: int) -> tuple[str, ...] | None:
    if type(output) is not bytes or not output or output[0] != count or len(output) > 1 + count * (1 + _MAX_TEXT):
        return None
    offset = 1
    values = []
    for _ in range(count):
        if offset >= len(output):
            return None
        size = output[offset]
        end = offset + size + 1
        if size > _MAX_TEXT or end > len(output) or not output[offset + 1:end].isascii():
            return None
        value = output[offset + 1:end].decode('ascii')
        if not _text(value):
            return None
        values.append(value)
        offset = end
    return tuple(values) if offset == len(output) else None


class CapabilityPilotOutcome(str, Enum):
    VERIFIED = 'verified'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
    RECOVERY_REQUIRED = 'recovery_required'
    ARCHIVE_ERROR = 'archive_error'


@dataclass(frozen=True, slots=True)
class CapabilityPilotResult:
    outcome: CapabilityPilotOutcome
    evaluation: Evaluation | None = None
    report_sha256: str | None = None
    run_manifest_sha256: str | None = None
    tests_sha256: str | None = None

    def paired_trials(self, pilot: CapabilityPilot, manifest: RunManifest, *, child: bool) -> tuple[Trial, ...]:
        """Project independently scored cases for a compatible training comparison."""
        evaluation = self.evaluation
        if (type(pilot) is not CapabilityPilot or type(manifest) is not RunManifest or type(child) is not bool
                or manifest.candidate_sha256 != pilot.program.sha256 or self.run_manifest_sha256 != manifest.sha256
                or self.tests_sha256 != pilot.tests_sha256
                or self.outcome not in (CapabilityPilotOutcome.VERIFIED, CapabilityPilotOutcome.FAILED)
                or evaluation is None or evaluation.verdict is Verdict.INVALID_OBSERVATION
                or len(evaluation.checks) != len(pilot.cases)):
            raise ValueError('paired capability trials require a complete result from this exact run manifest')
        trials = []
        for key, check in zip(pilot.trial_keys(), evaluation.checks, strict=True):
            verdict = Verdict.PASS if check.passed else Verdict.FAIL
            independent = Evaluation(key.case_id, Split.TRAIN, verdict, float(check.passed), (check,))
            trials.append(Trial(key, manifest, child, evaluation=independent))
        return tuple(trials)


def execute_capability_pilot(ledger: ControlLedger, run_id: str, manifest: RunManifest, pilot: CapabilityPilot,
                             approval: FixtureHostApproval, backend: FixtureBackend, *,
                             archive: ActivityArchive | None = None, cancellation: Event | None = None,
                             telemetry: RunTelemetry | None = None) -> CapabilityPilotResult:
    if (type(pilot) is not CapabilityPilot or type(manifest) is not RunManifest or type(approval) is not FixtureHostApproval
            or manifest.candidate_sha256 != pilot.program.sha256):
        raise ValueError('capability pilot requires a manifest pinned to this program')
    fixture = run_ledger_fixture(ledger, run_id, manifest, approval, backend, pilot.request, job_id=pilot.job_id,
                                 fingerprint=pilot.fingerprint(approval.image), wall_seconds=_WALL_SECONDS,
                                 steps=pilot.steps, cancellation=cancellation, archive=archive)
    if not fixture.cleanup_confirmed:
        return CapabilityPilotResult(CapabilityPilotOutcome.RECOVERY_REQUIRED)
    if fixture.outcome is FixtureLifecycleOutcome.CANCELLED:
        publish_job_event(archive, run_id, pilot.job_id, Split.TRAIN, ActivityKind.JOB_CANCELLED)
        ledger.settle(run_id, pilot.job_id, outcome='CANCELLED', tokens=0, steps=pilot.steps, cleanup_verified=True)
        return CapabilityPilotResult(CapabilityPilotOutcome.CANCELLED)

    evaluation = pilot.evaluate(fixture.output)
    outcome = CapabilityPilotOutcome.VERIFIED if evaluation.verdict is Verdict.PASS else CapabilityPilotOutcome.FAILED
    if telemetry is not None:
        telemetry.record_verification(pilot.job_id, Split.TRAIN, evaluation.verdict)
    report = _encoded({'schema_version': 1, 'kind': pilot.program.kind.value, 'capability': pilot.job_id,
                       'program_sha256': pilot.program.sha256, 'tests_sha256': pilot.tests_sha256,
                       'fixture_sha256': pilot.fingerprint(approval.image), 'image_id': approval.image.image_id,
                       'run_manifest_sha256': manifest.sha256,
                       'transport': fixture.outcome.value, 'verdict': evaluation.verdict.value, 'score': evaluation.score,
                       'cases': len(pilot.cases), 'passed': sum(check.passed for check in evaluation.checks)})
    if archive is not None:
        try:
            archive.append(ActivityDraft(run_id, ActivityKind.ARTIFACT, job_id=pilot.job_id, split=Split.TRAIN),
                           payload=report, artifact=ArtifactInfo('capability-pilot.json', ArtifactKind.TEXT))
            kind = ActivityKind.JOB_FINISHED if evaluation.verdict is Verdict.PASS else ActivityKind.JOB_FAILED
            archive.append(ActivityDraft(run_id, kind, job_id=pilot.job_id, split=Split.TRAIN))
        except (ArchiveError, ValueError):
            outcome = CapabilityPilotOutcome.ARCHIVE_ERROR
    status = 'COMPLETED' if outcome is CapabilityPilotOutcome.VERIFIED else 'FAILED'
    ledger.settle(run_id, pilot.job_id, outcome=status, tokens=0, steps=pilot.steps, cleanup_verified=True)
    digest = hashlib.sha256(report).hexdigest() if outcome is not CapabilityPilotOutcome.ARCHIVE_ERROR else None
    return CapabilityPilotResult(outcome, evaluation, digest, manifest.sha256, pilot.tests_sha256)


def reference_pilot(name: str) -> CapabilityPilot:
    key = CapabilityKey(name, 1)
    if name == 'trim-tool':
        return CapabilityPilot(CapabilityProgram(key, CapabilityKind.TOOL, (Operation.TRIM,)),
                               (('  Alpha  ', 'Alpha'), ('\tMixed Case', 'Mixed Case'), ('No change', 'No change'), (' \t', '')))
    if name == 'normalize-skill':
        operations = (Operation.UNDERSCORES, Operation.TRIM, Operation.COLLAPSE, Operation.LOWER)
        return CapabilityPilot(CapabilityProgram(key, CapabilityKind.SKILL, operations),
                               ((' ALPHA__BETA ', 'alpha beta'), ('\tMIXED   Case', 'mixed case'),
                                ('same', 'same'), ('__\t', '')))
    raise ValueError('unknown built-in capability pilot')


def pilot_spec(pilot: CapabilityPilot, image: PinnedSandboxImage) -> dict:
    return {'schema_version': 1, 'job_id': pilot.job_id, 'image_id': image.image_id,
            'candidate_sha256': pilot.program.sha256, 'benchmark_suite_sha256': pilot.fingerprint(image),
            'tests_sha256': pilot.tests_sha256, 'job_wall_seconds': _WALL_SECONDS, 'steps': pilot.steps}


def prepare_capability_context(context: Path) -> dict:
    return build_static_fixture_context(context, FIXTURE_SOURCES / 'capability-fixture' / 'worker.c')
