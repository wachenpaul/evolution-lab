"""Shared ledger admission and cleanup accounting for approved Docker fixtures."""

from __future__ import annotations

from dataclasses import asdict, replace
from threading import Event
import time

from .archive import ActivityArchive, ActivityKind
from .control import ControlError, ControlLedger, WorkerCancellation
from .evaluation import Split
from .publishers import publish_job_event
from .run_manifest import RunManifest
from .sandbox import FixtureRequest, WorkspaceMount
from .sandbox_lifecycle import FixtureBackend, FixtureHostApproval, FixtureLifecycleOutcome, FixtureLifecycleResult, execute_fixture


class FixtureAdmissionError(ControlError):
    """The ledger rejected a reservation before any worker was contacted."""


def run_ledger_fixture(ledger: ControlLedger, run_id: str, manifest: RunManifest, approval: FixtureHostApproval,
                       backend: FixtureBackend, request: FixtureRequest, *, job_id: str, fingerprint: str,
                       wall_seconds: int, steps: int, cancellation: Event | None = None,
                       workspace: WorkspaceMount | None = None, archive: ActivityArchive | None = None,
                       split: Split = Split.TRAIN) -> FixtureLifecycleResult:
    """Reserve one pinned fixture and retain the reservation if cleanup is uncertain."""
    worker_cancel = WorkerCancellation(ledger, run_id, job_id, cancellation)
    run = ledger.view(run_id)
    if (run['manifest'] != asdict(manifest)
            or run['preflight_ref'] != approval.preflight_report_sha256
            or manifest.policy_sha256 != approval.host_policy_sha256
            or manifest.benchmark_suite_sha256 != fingerprint):
        raise ValueError('Docker fixture does not match the recorded run and host approval')
    try:
        ledger.reserve(run_id, job_id, tokens=1, steps=steps, wall_seconds=wall_seconds)
    except ControlError as error:
        raise FixtureAdmissionError(str(error)) from error
    publish_job_event(archive, run_id, job_id, split, ActivityKind.JOB_STARTED)
    try:
        fixture = execute_fixture(backend, approval, request, deadline=time.monotonic() + wall_seconds,
                                  cancellation=worker_cancel, workspace=workspace)
    except BaseException:
        ledger.mark_worker_uncertain(run_id, job_id)
        raise
    if not fixture.cleanup_confirmed:
        ledger.mark_worker_uncertain(run_id, job_id, worker_ref=fixture.container_id)
        return fixture
    if (fixture.outcome in (FixtureLifecycleOutcome.CANCELLED, FixtureLifecycleOutcome.TIMED_OUT)
            or not ledger.worker_may_continue(run_id, job_id) or worker_cancel.is_set()):
        return replace(fixture, outcome=FixtureLifecycleOutcome.CANCELLED, output=None)
    return fixture
