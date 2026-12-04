"""Version 1 management API input and output contracts."""

from typing import Annotated, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from .run_manifest import MAX_SAFE_INTEGER

Revision = Annotated[int, Field(ge=0, le=MAX_SAFE_INTEGER)]
Positive = Annotated[int, Field(ge=1, le=MAX_SAFE_INTEGER)]
Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_.-]+$')]
SHA256 = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]
Action = Literal['start', 'pause', 'drain', 'resume', 'stop']
Window = Literal['5m', '15m', '1h', 'run']


class StrictInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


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


class RunControl(BaseModel):
    id: str
    mode: Literal['synthetic-fixtures'] | None = None
    state: str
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


class Job(BaseModel):
    id: str
    status: str
    deadline: float
    tokens_reserved: int
    steps_reserved: int
    tokens_used: int | None
    steps_used: int | None


class AuditEvent(BaseModel):
    seq: int
    run_id: str
    at: float
    kind: str
    payload: dict[str, str | int | float | bool | None]


class ActivityEvent(BaseModel):
    cursor: int
    occurred_at: float
    run_id: str
    kind: str
    job_id: str | None
    turn_id: str | None
    generation_id: str | None
    step: int | None


class Health(BaseModel):
    schema_version: Literal[1] = 1
    status: Literal['ok'] = 'ok'
    runtime_enabled: bool


class Metric(BaseModel):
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


class Record(BaseModel):
    id: str
    label: str
    kind: str
    status: str
    detail: str | None = None


class ArtifactRecord(BaseModel):
    id: int
    name: str
    kind: Literal['text', 'diff', 'png', 'snapshot']
    size: int
    sha256: str
    occurred_at: float
    job_id: str | None
    snapshot_sha256: str | None


T = TypeVar('T')


class Page(BaseModel, Generic[T]):
    items: list[T]
    next_cursor: str | int | None = None
