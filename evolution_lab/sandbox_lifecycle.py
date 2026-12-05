"""Trusted lifecycle for one explicitly approved synthetic container fixture.

The caller supplies the approved daemon adapter and an existing admission
reservation. The adapter implements bounded I/O and deadline enforcement.
A result releases raw fixture output only after independent exit and removal
checks. There is no default daemon connection or autonomous worker launcher.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from threading import Event
import time
from typing import Protocol

from .run_manifest import SHA256
from .sandbox import (FixtureRequest, PinnedSandboxImage, SandboxError, SandboxPlan, WorkspaceMount, prepare_fixture,
                      verify_created_container)


class FixtureBackend(Protocol):
    def inspect_image(self, image_id: str, *, deadline: float, cancellation: Event | None) -> object: ...

    def create(self, plan: SandboxPlan, *, deadline: float, cancellation: Event | None) -> str: ...

    def inspect(self, identifier: str, *, deadline: float, cancellation: Event | None) -> object: ...

    def start_attached(self, identifier: str, stdin: bytes, *, deadline: float,
                       cancellation: Event | None, max_output_bytes: int | None) -> bytes: ...

    def remove(self, identifier: str, *, deadline: float) -> None: ...

    def exists(self, identifier: str, *, deadline: float) -> bool: ...


class FixtureOutputLimit(SandboxError):
    """The combined fixture transport output exceeded its fixed ceiling."""


@dataclass(frozen=True, slots=True)
class FixtureHostApproval:
    image: PinnedSandboxImage
    host_policy_sha256: str
    preflight_report_sha256: str

    def __post_init__(self):
        if type(self.image) is not PinnedSandboxImage or any(
            type(digest) is not str or SHA256.fullmatch(digest) is None
            for digest in (self.host_policy_sha256, self.preflight_report_sha256)
        ):
            raise SandboxError('trusted fixture requires pinned host approval and image evidence')


class FixtureLifecycleOutcome(str, Enum):
    EXITED = 'exited'
    WORKER_FAILED = 'worker_failed'
    REJECTED = 'rejected'
    CANCELLED = 'cancelled'
    TIMED_OUT = 'timed_out'
    OUTPUT_LIMIT = 'output_limit'
    ADAPTER_ERROR = 'adapter_error'
    RECOVERY_REQUIRED = 'recovery_required'


@dataclass(frozen=True, slots=True)
class FixtureLifecycleResult:
    outcome: FixtureLifecycleOutcome
    cleanup_confirmed: bool
    container_id: str | None = None
    exit_code: int | None = None
    output: bytes | None = None


def _check(deadline: float, cancellation: Event | None) -> None:
    if cancellation is not None and cancellation.is_set():
        raise InterruptedError('fixture worker cancelled')
    if time.monotonic() >= deadline:
        raise TimeoutError('fixture deadline elapsed')


def _outcome(error: Exception) -> FixtureLifecycleOutcome:
    if isinstance(error, FixtureOutputLimit):
        return FixtureLifecycleOutcome.OUTPUT_LIMIT
    if isinstance(error, TimeoutError):
        return FixtureLifecycleOutcome.TIMED_OUT
    if isinstance(error, InterruptedError):
        return FixtureLifecycleOutcome.CANCELLED
    if isinstance(error, SandboxError):
        return FixtureLifecycleOutcome.REJECTED
    return FixtureLifecycleOutcome.ADAPTER_ERROR


def _exit_status(observation: object, identifier: str, image: PinnedSandboxImage) -> int:
    if type(observation) is not dict or observation.get('Id') != identifier or observation.get('Image') != image.image_id:
        raise SandboxError('fixture exit inspection has a different identity')
    state = observation.get('State')
    if (type(state) is not dict or state.get('Status') != 'exited' or state.get('Running') is not False
            or type(state.get('Pid')) is not int or state['Pid'] != 0
            or type(state.get('ExitCode')) is not int or not 0 <= state['ExitCode'] <= 255):
        raise SandboxError('fixture exit requires trusted process termination evidence')
    if state.get('OOMKilled') is True or state.get('Error'):
        raise SandboxError('fixture runtime reported a process failure')
    return state['ExitCode']


def _remove_and_verify(backend: FixtureBackend, identifier: str) -> bool:
    deadline = time.monotonic() + 5
    try:
        backend.remove(identifier, deadline=deadline)
        _check(deadline, None)
        absent = backend.exists(identifier, deadline=deadline) is False
        _check(deadline, None)
        return absent
    except Exception:
        return False


def execute_fixture(backend: FixtureBackend, approval: FixtureHostApproval, request: FixtureRequest, *,
                    deadline: float | None = None, cancellation: Event | None = None,
                    workspace: WorkspaceMount | None = None) -> FixtureLifecycleResult:
    """Inspect, start and retire exactly one trusted fixture container.

    With a workspace, the container's /work is the supervisor's prepared host
    directory. ``cleanup_confirmed`` then also means that no process of this
    worker can still write to it.
    """
    if (type(approval) is not FixtureHostApproval or type(request) is not FixtureRequest
            or (workspace is not None and type(workspace) is not WorkspaceMount)):
        raise SandboxError('explicit trusted fixture approval and request required')
    ceiling = time.monotonic() + SandboxPlan.wall_seconds
    if deadline is not None and (type(deadline) not in (int, float) or not -1e15 < deadline < 1e15
                                 or not math.isfinite(deadline)):
        raise SandboxError('invalid fixture deadline')
    if cancellation is not None and not isinstance(cancellation, Event):
        raise SandboxError('invalid fixture cancellation event')
    expires = ceiling if deadline is None else min(deadline, ceiling)
    limits = {'deadline': expires, 'cancellation': cancellation}

    try:
        _check(expires, cancellation)
        image = backend.inspect_image(approval.image.image_id, **limits)
        plan = prepare_fixture(approval.image, request, image, workspace=workspace)
        _check(expires, cancellation)
    except Exception as error:
        return FixtureLifecycleResult(_outcome(error), True)

    try:
        identifier = backend.create(plan, **limits)
    except Exception:
        return FixtureLifecycleResult(FixtureLifecycleOutcome.RECOVERY_REQUIRED, False)
    if type(identifier) is not str or SHA256.fullmatch(identifier) is None:
        return FixtureLifecycleResult(FixtureLifecycleOutcome.RECOVERY_REQUIRED, False)

    output = None
    exit_code = None
    try:
        _check(expires, cancellation)
        inspected = backend.inspect(identifier, **limits)
        verify_created_container(plan, inspected, created_id=identifier)
        _check(expires, cancellation)
        captured = backend.start_attached(identifier, plan.stdin, max_output_bytes=plan.max_output_bytes, **limits)
        _check(expires, cancellation)
        if type(captured) is not bytes or (plan.max_output_bytes is not None and len(captured) > plan.max_output_bytes):
            outcome = FixtureLifecycleOutcome.OUTPUT_LIMIT
        else:
            exit_code = _exit_status(backend.inspect(identifier, **limits), identifier, approval.image)
            _check(expires, cancellation)
            outcome = FixtureLifecycleOutcome.EXITED if exit_code == 0 else FixtureLifecycleOutcome.WORKER_FAILED
            if exit_code == 0:
                output = captured
    except Exception as error:
        outcome = _outcome(error)
    finally:
        cleaned = _remove_and_verify(backend, identifier)
    if not cleaned:
        return FixtureLifecycleResult(FixtureLifecycleOutcome.RECOVERY_REQUIRED, False, identifier)
    return FixtureLifecycleResult(outcome, True, identifier, exit_code, output)
