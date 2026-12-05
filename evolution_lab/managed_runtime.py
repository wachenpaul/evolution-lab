"""One explicitly prepared synthetic run behind the ordinary operator controls."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
import logging
from threading import Event, Lock, Thread

from .api import PreflightDecision
from .archive import ActivityArchive, ActivityDraft, ActivityKind
from .benchmarks import BenchmarkSuite
from .control import ControlError, ControlLedger, TERMINAL
from .evaluation import Split
from .fixture_runner import FixtureRunnerError, FixtureSupervisor, archive_fixture_completion
from .metrics import MetricStore
from .publishers import NvidiaSmi, RunTelemetry


_LOG = logging.getLogger(__name__)
_SESSION_STATES = frozenset({'RUNNING', 'PAUSING', 'DRAINING', 'PAUSED', 'STOPPING', 'RECOVERY_REQUIRED'})


class ManagedFixtureRuntime:
    """Schedule only one pinned training fixture suite, after operator Start."""

    def __init__(self, ledger: ControlLedger, run_id: str, suite: BenchmarkSuite, *,
                 parallelism: int = 2, archive: ActivityArchive | None = None, publication_sha256: str | None = None,
                 metrics: MetricStore | None = None, gpu: NvidiaSmi | None = None):
        if type(suite) is not BenchmarkSuite or any(case.request.split is not Split.TRAIN for case in suite.cases):
            raise ValueError('managed fixture runs require a training-only reference suite')
        ActivityDraft(run_id, ActivityKind.RUN_STARTED)
        self._ledger = ledger
        self._run_id = run_id
        self._suite = suite
        self._archive = archive
        self._metrics = metrics
        self._gpu = gpu
        self._telemetry: RunTelemetry | None = None
        self._telemetry_done = False
        self._runner = FixtureSupervisor.prepare(ledger, run_id, suite, parallelism=parallelism,
                                                 job_wall_seconds=4, run_wall_seconds=60, publication_sha256=publication_sha256)
        view = ledger.view(run_id)
        self._manifest_hash = view['manifest_hash']
        self._report = view['preflight_ref']
        self._published_start = False
        self._published_end = False
        self._lifecycle = Lock()
        self._faulted = False

    def authorize(self, action: str, run: Mapping) -> bool:
        return (not self._faulted and action in ('start', 'resume') and run['id'] == self._run_id
                and run['manifest_hash'] == self._manifest_hash and run['preflight_ref'] == self._report)

    def preflight(self, run: Mapping) -> PreflightDecision:
        approved = self.authorize('start', run)
        return PreflightDecision(self._report if approved else 'not-bound-to-fixture-runtime', approved)

    def resume_command(self, run_id: str, command: Mapping) -> dict:
        if run_id != self._run_id:
            raise ControlError('checkpoint is not bound to the fixture runtime')
        try:
            return self._runner.resume_control(command_id=command['command_id'], actor=command['actor'],
                                               reason=command['reason'], expected_revision=command['expected_revision'],
                                               confirmed=command['confirmed'])
        except FixtureRunnerError as error:
            raise ControlError(str(error)) from error

    def tick(self):
        before = self._ledger.view(self._run_id)
        if self._archive is not None and before['state'] in _SESSION_STATES and not self._published_start:
            self._archive.append(ActivityDraft(self._run_id, ActivityKind.RUN_STARTED))
            self._published_start = True
        if (self._metrics is not None and self._telemetry is None and not self._telemetry_done
                and before['state'] in _SESSION_STATES):
            self._telemetry = RunTelemetry(self._metrics, self._run_id, gpu=self._gpu).start()
        progress = self._runner.tick()
        if self._telemetry is not None and progress.state in TERMINAL:
            self._close_telemetry()
        if self._archive is not None and self._published_start and progress.state in TERMINAL and not self._published_end:
            summary = self._runner.training_summary()
            report = {'id': self._run_id, 'mode': 'synthetic-fixtures', 'state': progress.state,
                      'suite_sha256': self._suite.sha256, 'cases': len(self._suite.cases), 'valid': summary.passed}
            archive_fixture_completion(self._archive, self._run_id, self._runner.results, report, suite=self._suite)
            self._published_end = True
        return progress

    def _close_telemetry(self):
        telemetry, self._telemetry = self._telemetry, None
        if telemetry is None:
            return
        self._telemetry_done = True
        for result in self._runner.results:
            if result.evaluation is not None:
                telemetry.record_verification(result.job_id, result.split, result.evaluation.verdict)
        telemetry.close()

    def _shutdown(self):
        for _ in range(3):
            run = self._ledger.view(self._run_id)
            if run['state'] not in _SESSION_STATES:
                return
            if run['state'] == 'STOPPING':
                break
            try:
                self._ledger.command(self._run_id, command_id='fixture-runtime-shutdown', actor='fixture-runtime',
                                     action='stop', expected_revision=run['revision'], confirmed=True,
                                     reason='Managed fixture service is shutting down')
            except ControlError:
                continue
            break
        if self._ledger.view(self._run_id)['state'] == 'STOPPING':
            if self._faulted:
                self._runner.tick()
            else:
                self.tick()

    def _loop(self, stop: Event):
        try:
            while not stop.wait(.1):
                progress = self.tick()
                if progress.state in TERMINAL:
                    return
                if progress.blocked_reason is not None:
                    break
        except Exception:
            self._faulted = True
            _LOG.error('Managed fixture runtime encountered a local execution or archive error')
        try:
            self._shutdown()
        except Exception:
            _LOG.error('Managed fixture shutdown requires operator reconciliation')
        try:
            self._close_telemetry()
        except Exception:
            _LOG.error('Managed fixture telemetry could not be closed')

    @contextmanager
    def running(self):
        """Own one background fixture loop for the lifetime of the loopback server."""
        if self._faulted or not self._lifecycle.acquire(blocking=False):
            raise ControlError('fixture runtime is already running')
        try:
            stop = Event()
            thread = Thread(target=self._loop, args=(stop,), name='fixture-supervisor', daemon=True)
            thread.start()
            try:
                yield
            finally:
                stop.set()
                thread.join(timeout=8)
                if thread.is_alive():
                    self._faulted = True
                    raise ControlError('fixture runtime shutdown requires operator reconciliation')
        finally:
            self._lifecycle.release()
