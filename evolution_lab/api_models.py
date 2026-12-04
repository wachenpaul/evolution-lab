"""Version 1 management API input and output contracts."""

from typing import Annotated, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from .curriculum import FrontierAssessment
from .run_manifest import MAX_SAFE_INTEGER

Revision = Annotated[int, Field(ge=0, le=MAX_SAFE_INTEGER)]
Positive = Annotated[int, Field(ge=1, le=MAX_SAFE_INTEGER)]
Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_.-]+$')]
SHA256 = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]
Action = Literal['start', 'pause', 'drain', 'resume', 'stop']
Window = Literal['5m', '15m', '1h', 'run']
RunState = Literal[
    'DRAFT', 'PREFLIGHT', 'READY', 'RUNNING', 'PAUSING', 'DRAINING', 'PAUSED', 'STOPPING',
    'STOPPED', 'COMPLETED', 'FAILED', 'RECOVERY_REQUIRED',
]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class OutputModel(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class CurriculumRow(OutputModel):
    capability: Identifier
    difficulty: Annotated[int, Field(ge=1, le=6)]
    assessment: FrontierAssessment


class CurriculumReport(OutputModel):
    suite_sha256: SHA256
    anchor_sha256: SHA256
    eligible_cases: Positive
    minimum_fresh_cases: Positive
    frontiers: Annotated[list[CurriculumRow], Field(max_length=256)]


class CurriculumDetail(OutputModel):
    source_sha256: SHA256 | None = None
    report: CurriculumReport | None = None


class BudgetInput(StrictInput):
    token_limit: Positive
    step_limit: Positive
    max_jobs: Positive
    wall_seconds: Positive


class ManifestInput(StrictInput):
    schema_version: Literal[1]
    upstream_commit: Annotated[str, Field(pattern=r'^[a-f0-9]{40}$')]
    candidate_sha256: SHA256
    model_checkpoint_sha256: SHA256
    inference_profile_sha256: SHA256
    benchmark_suite_sha256: SHA256
    environment_sha256: SHA256
    policy_sha256: SHA256
    seed: Revision
    budget: BudgetInput


class RunInput(StrictInput):
    id: Identifier
    manifest: ManifestInput


class PreflightInput(StrictInput):
    expected_revision: Revision


class CommandInput(PreflightInput):
    command_id: Identifier
    action: Action
    reason: Annotated[str, Field(min_length=1, max_length=256, pattern=r'\S')]
    confirmed: bool = False


class SchedulerInput(PreflightInput):
    slots: Annotated[int, Field(ge=1, le=64)]


class FactoryDecisionInput(PreflightInput):
    command_id: Identifier
    report_sha256: SHA256
    approved: bool


class MutationDecisionInput(PreflightInput):
    approve: bool
    reason: Annotated[str, Field(min_length=1, max_length=512, pattern=r'\S')]


class RunControl(OutputModel):
    id: str
    mode: Literal['synthetic-fixtures'] | None = None
    state: RunState
    revision: int
    manifest_hash: str
    deadline: float | None
    token_limit: int
    step_limit: int
    max_jobs: int
    scheduler_slots: int | None = None
    wall_seconds: int
    tokens_used: int
    steps_used: int
    tokens_reserved: int
    steps_reserved: int
    active_or_unknown_jobs: int
    admission_open: bool
    expired_active_jobs: list[str]
    clock_reliable: bool = False


class Job(OutputModel):
    id: str
    status: str
    deadline: float
    tokens_reserved: int
    steps_reserved: int
    tokens_used: int | None
    steps_used: int | None


class AuditEvent(OutputModel):
    seq: int
    run_id: str
    at: float
    kind: str
    payload: dict[str, str | int | float | bool | None]


class ActivityEvent(OutputModel):
    cursor: int
    occurred_at: float
    run_id: str
    kind: str
    job_id: str | None
    turn_id: str | None
    generation_id: str | None
    step: int | None


class Health(OutputModel):
    schema_version: Literal[1] = 1
    status: Literal['ok'] = 'ok'
    runtime_enabled: bool


class Metric(OutputModel):
    ts: float
    run_id: str
    scope: str
    worker_id: str | None = None
    metric: str
    value: float | None
    unit: str
    source: str
    window: Window
    quality: Literal['observed', 'estimated', 'stale', 'unavailable']


class Record(OutputModel):
    id: str
    label: str
    kind: str
    status: str
    detail: str | None = None


class ArtifactRecord(OutputModel):
    id: int
    name: str
    kind: Literal['text', 'diff', 'png', 'snapshot']
    size: int
    sha256: str
    occurred_at: float
    job_id: str | None
    snapshot_sha256: str | None


class FactoryReviewDetail(OutputModel):
    revision: int
    id: str
    family: str
    version: int
    state: str
    editable: bool
    report_sha256: str | None
    reference_passed: bool | None
    verifier_reviewed: bool | None
    negative_cases: int | None
    negatives_rejected: int | None


class MutationReviewDetail(OutputModel):
    revision: int
    id: str
    parent_sha256: str
    child_sha256: str
    state: str
    outcome: str
    editable: bool
    can_approve: bool


T = TypeVar('T')


class Page(OutputModel, Generic[T]):
    items: list[T]
    next_cursor: str | int | None = None
