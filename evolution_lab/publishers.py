"""Trusted publishers for run activity, request metrics and GPU telemetry.

Everything here runs in the supervisor. Workers and models never call these
publishers and never supply their values directly: request timing comes from
the supervisor's monotonic clock, token counts from validated provider frames,
verdicts from the independent verifier and hardware values from ``nvidia-smi``.

Telemetry is evidence, not control. A failed metric write never changes a job
outcome or a ledger settlement. It only withdraws the coverage claim of later
windows, so the projection reports ``unavailable`` instead of a wrong number.
GPU time is the run's reservation (see ``DECISIONS.md``).
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import math
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from threading import Event, Lock, Thread
import time
from typing import Callable

from .archive import ActivityArchive, ActivityDraft, ActivityKind, ArchiveError
from .evaluation import Split, Verdict
from .metrics import (IDENTIFIER, WINDOW_WIDTHS, GpuInterval, HardwareSummary, MetricError, MetricStore, MetricWindow,
                      RequestMeasurement, RequestOutcome, VerificationMeasurement)


_LOG = logging.getLogger(__name__)
_STORE_ERRORS = (MetricError, sqlite3.Error, OSError)
_REQUEST_OUTCOMES = {'completed': RequestOutcome.COMPLETED, 'cancelled': RequestOutcome.CANCELLED,
                     'deadline_exceeded': RequestOutcome.TIMED_OUT}
_ROLLING = tuple(label for label, width in WINDOW_WIDTHS.items() if width is not None)
DEFAULT_TICK_SECONDS = 300.0
DEFAULT_SAMPLE_SECONDS = 5.0
MAX_SMI_OUTPUT = 4096


# Activity events -------------------------------------------------------------------------------------------------


def publish_job_event(archive: ActivityArchive | None, run_id: str, job_id: str, split: Split, kind: ActivityKind,
                      payload: dict | None = None) -> bool:
    """Best-effort job lifecycle event; terminal events stay with each job path."""
    if archive is None:
        return True
    body = None if payload is None else json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()
    try:
        archive.append(ActivityDraft(run_id, kind, job_id=job_id, split=split), payload=body)
    except (ArchiveError, ValueError, sqlite3.Error, OSError):
        _LOG.warning('Activity archive did not accept a %s event', kind.value)
        return False
    return True


def publish_run_event(archive: ActivityArchive | None, run_id: str, kind: ActivityKind) -> bool:
    if archive is None:
        return True
    try:
        archive.append(ActivityDraft(run_id, kind))
    except (ArchiveError, ValueError, sqlite3.Error, OSError):
        _LOG.warning('Activity archive did not accept a %s event', kind.value)
        return False
    return True


class ActivityObserver:
    """Archive one agent session's turns and tool results as redacted metadata.

    Payloads hold status, counts and durations. Model text, tool arguments and
    page content never enter these events. Tool names come from the declared,
    already validated tool set.
    """

    def __init__(self, archive: ActivityArchive, run_id: str, job_id: str, split: Split):
        ActivityDraft(run_id, ActivityKind.JOB_STARTED, job_id=job_id, split=split)
        self._archive = archive
        self._run_id = run_id
        self._job_id = job_id
        self._split = split
        self.failed = False

    def record(self, event) -> None:
        if self.failed:
            return
        seconds = max(0.0, event.finished - event.started)
        scope = {'job_id': self._job_id, 'split': self._split, 'turn_id': f'turn-{event.turn}'}
        if event.kind == 'turn':
            draft = ActivityDraft(self._run_id, ActivityKind.TURN_FINISHED, **scope)
            payload = {'status': event.status, 'seconds': round(seconds, 6), 'prompt_tokens': event.prompt_tokens,
                       'completion_tokens': event.completion_tokens}
        elif event.kind == 'tool':
            draft = ActivityDraft(self._run_id, ActivityKind.TOOL_RESULT, step=event.step, **scope)
            payload = {'tool': event.tool, 'status': event.status, 'seconds': round(seconds, 6)}
        else:
            return
        try:
            self._archive.append(draft, payload=json.dumps(payload, sort_keys=True, separators=(',', ':')).encode())
        except (ArchiveError, ValueError, sqlite3.Error, OSError):
            self.failed = True
            _LOG.warning('Activity archive stopped accepting turn events for a job')


class Observers:
    """Deliver one agent event to several trusted observers."""

    def __init__(self, *observers):
        self._observers = tuple(observer for observer in observers if observer is not None)

    def record(self, event) -> None:
        for observer in self._observers:
            observer.record(event)


# GPU telemetry -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GpuReading:
    """One ``nvidia-smi`` point sample. ``None`` means the device did not report it."""

    utilization_percent: float | None
    memory_used_mib: float | None
    memory_total_mib: float | None
    temperature_c: float | None
    power_w: float | None


_SMI_FIELDS = ('utilization.gpu', 'memory.used', 'memory.total', 'temperature.gpu', 'power.draw')
_SMI_BOUNDS = (100, 2**24, 2**24, 200, 10_000)


def parse_nvidia_smi(output: str) -> GpuReading | None:
    """Parse one ``--format=csv,noheader,nounits`` line; reject anything else."""
    if type(output) is not str or len(output) > MAX_SMI_OUTPUT:
        return None
    lines = [line for line in output.splitlines() if line.strip()]
    if len(lines) != 1:
        return None
    fields = [field.strip() for field in lines[0].split(',')]
    if len(fields) != len(_SMI_FIELDS):
        return None
    values = []
    for text, maximum in zip(fields, _SMI_BOUNDS):
        if text.strip('[]') in ('N/A', 'Not Supported', 'Unknown Error', 'Insufficient Permissions'):
            values.append(None)
            continue
        try:
            value = float(text)
        except ValueError:
            return None
        if not math.isfinite(value) or not 0 <= value <= maximum:
            return None
        values.append(value)
    reading = GpuReading(*values)
    if (reading.memory_used_mib is not None and reading.memory_total_mib is not None
            and reading.memory_used_mib > reading.memory_total_mib):
        return None
    return reading


class NvidiaSmi:
    """Poll one GPU through ``nvidia-smi``. Unavailable tools or devices read as ``None``."""

    def __init__(self, executable: str | Path = 'nvidia-smi', *, gpu_index: int = 0, timeout_seconds: float = 5.0,
                 runner: Callable = subprocess.run):
        if type(gpu_index) is not int or not 0 <= gpu_index <= 63:
            raise ValueError('invalid GPU index')
        if type(timeout_seconds) not in (int, float) or not 0 < timeout_seconds <= 30:
            raise ValueError('invalid nvidia-smi timeout')
        text = os.fspath(executable)
        resolved = text if os.path.isabs(text) else shutil.which(text)
        self.executable = resolved if resolved is not None and os.path.isfile(resolved) else None
        self.gpu_index = gpu_index
        self._timeout = float(timeout_seconds)
        self._runner = runner
        self.last_error: str | None = None

    @property
    def available(self) -> bool:
        return self.executable is not None

    def read(self) -> GpuReading | None:
        if self.executable is None:
            self.last_error = 'nvidia-smi was not found'
            return None
        argv = [self.executable, f'--id={self.gpu_index}', f'--query-gpu={",".join(_SMI_FIELDS)}',
                '--format=csv,noheader,nounits']
        try:
            completed = self._runner(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=self._timeout,
                                     env=smi_environment(), check=False)
        except subprocess.TimeoutExpired:
            self.last_error = f'nvidia-smi did not answer within {self._timeout:g} s'
            return None
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            self.last_error = f'nvidia-smi could not run ({type(error).__name__})'
            return None
        if completed.returncode != 0 or type(completed.stdout) is not bytes:
            self.last_error = f'nvidia-smi exited with code {completed.returncode}{_smi_detail(completed)}'
            return None
        try:
            reading = parse_nvidia_smi(completed.stdout.decode('ascii'))
        except UnicodeDecodeError:
            reading = None
        self.last_error = None if reading is not None else 'nvidia-smi printed an unexpected line'
        return reading


_WINDOWS_SMI_VARIABLES = ('SystemRoot', 'windir', 'SystemDrive', 'ProgramData', 'ProgramFiles', 'ProgramW6432',
                          'CommonProgramFiles', 'TEMP', 'TMP', 'PATH')


def smi_environment(environ=None, windows: bool | None = None) -> dict[str, str]:
    """Return the small environment ``nvidia-smi`` runs with.

    On POSIX a fixed search path suffices. Windows programs need ``SystemRoot``
    and related variables to start at all (DLL loading, Winsock), and the
    driver's ``nvidia-smi.exe`` finds ``nvml.dll`` through ``PATH``.
    """
    windows = os.name == 'nt' if windows is None else windows
    if not windows:
        return {'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'}
    environ = os.environ if environ is None else environ
    folded = {key.upper(): value for key, value in environ.items()}
    kept = {name: folded[name.upper()] for name in _WINDOWS_SMI_VARIABLES if name.upper() in folded}
    kept['LC_ALL'] = 'C'
    return kept


def _smi_detail(completed) -> str:
    """Return a short, single-line hint from nvidia-smi's own output for diagnostics."""
    for stream in (getattr(completed, 'stderr', None), completed.stdout):
        if type(stream) is bytes and stream.strip():
            line = stream.decode('ascii', 'replace').strip().splitlines()[0]
            return ': ' + ''.join(ch if ch.isprintable() else '?' for ch in line)[:200]
    return ''


class _HardwareAccumulator:
    def __init__(self):
        self.readings: list[GpuReading] = []

    def add(self, reading: GpuReading | None) -> None:
        if reading is not None:
            self.readings.append(reading)

    def summary(self, run_id: str, summary_id: str, start_s: float, end_s: float,
                gpu_index: int) -> HardwareSummary | None:
        readings, self.readings = self.readings, []
        if not readings:
            return None

        def complete(field):
            values = [getattr(reading, field) for reading in readings]
            return None if any(value is None for value in values) else values

        utilization = complete('utilization_percent')
        memory = complete('memory_used_mib')
        total = complete('memory_total_mib')
        temperature = complete('temperature_c')
        power = complete('power_w')
        return HardwareSummary(
            run_id, summary_id, start_s, end_s, gpu_index, len(readings),
            utilization_mean_percent=None if utilization is None else math.fsum(utilization) / len(utilization),
            utilization_max_percent=None if utilization is None else max(utilization),
            memory_used_max_mib=None if memory is None else max(memory),
            memory_total_mib=None if total is None else total[-1],
            temperature_max_c=None if temperature is None else max(temperature),
            power_mean_w=None if power is None else math.fsum(power) / len(power),
            power_max_w=None if power is None else max(power))


# Run telemetry -----------------------------------------------------------------------------------------------------


class _RequestObserver:
    def __init__(self, telemetry: RunTelemetry, job_id: str):
        self._telemetry = telemetry
        self._job_id = job_id

    def record(self, event) -> None:
        if event.kind == 'turn':
            self._telemetry._record_turn(self._job_id, event)


class RunTelemetry:
    """Publish one run's request, verifier, GPU reservation and hardware evidence.

    Offsets are seconds on the supervisor's monotonic clock since this object
    was created, which is the start of supervised execution. Each tick closes a
    GPU reservation segment, stores the hardware points gathered since the last
    tick and records the windows that are due. A request's finish offset is the
    moment the supervisor records it, so no request can finish inside a window
    that was already published.
    """

    def __init__(self, store: MetricStore, run_id: str, *, gpu: NvidiaSmi | None = None,
                 tick_seconds: float = DEFAULT_TICK_SECONDS, sample_seconds: float = DEFAULT_SAMPLE_SECONDS,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time):
        if type(store) is not MetricStore or type(run_id) is not str or IDENTIFIER.fullmatch(run_id) is None:
            raise ValueError('typed metric store and run ID required')
        if gpu is not None and type(gpu) is not NvidiaSmi:
            raise ValueError('typed GPU sampler required')
        for value in (tick_seconds, sample_seconds):
            if type(value) not in (int, float) or not 0 < value <= 3600:
                raise ValueError('invalid telemetry interval')
        self.run_id = run_id
        self._store = store
        self._gpu = gpu
        self._tick_seconds = float(tick_seconds)
        self._sample_seconds = float(sample_seconds)
        self._clock = clock
        self._wall = wall
        self._origin = clock()
        self._lock = Lock()
        self._hardware = _HardwareAccumulator()
        self._requests_ok = True
        self._verifications_ok = True
        self._gpu_ok = True
        self._reserved_until = 0.0
        self._segments = 0
        self._summaries = 0
        self._last_tick = 0.0
        self._window_ends = {label: 0.0 for label in _ROLLING}
        self._run_window_end = 0.0
        self._stop = Event()
        self._thread: Thread | None = None
        self._closed = False

    def _now(self) -> float:
        return max(0.0, self._clock() - self._origin)

    def observer(self, job_id: str) -> _RequestObserver:
        """An ``AgentObserver`` that turns each model turn into a request record.

        Output of an unfinished request is discarded by the supervisor, so it
        counts as zero accepted tokens. Its prompt cost is kept when reported.
        """
        return _RequestObserver(self, job_id)

    def _record_turn(self, job_id: str, event) -> None:
        with self._lock:
            if self._closed:
                return
            started = min(max(0.0, event.started - self._origin), self._now())
            finished = max(self._now(), math.nextafter(started, math.inf))
            outcome = _REQUEST_OUTCOMES.get(event.status, RequestOutcome.ERROR)
            done = outcome is RequestOutcome.COMPLETED
            try:
                measurement = RequestMeasurement(
                    self.run_id, f'{job_id}.turn-{event.turn}', job_id, started, started, finished, outcome,
                    accepted_output_tokens=event.completion_tokens if done else 0,
                    prompt_tokens=event.prompt_tokens)
                self._store.record_request(measurement)
            except _STORE_ERRORS:
                self._requests_ok = False
                _LOG.warning('Request telemetry is incomplete from now on')

    def record_verification(self, evaluation_id: str, split: Split, verdict: Verdict) -> None:
        """Count an independent verdict. Locked holdout never enters metric evidence."""
        if split not in (Split.TRAIN, Split.VALIDATION):
            return
        with self._lock:
            if self._closed:
                return
            try:
                self._store.record_verification(
                    VerificationMeasurement(self.run_id, evaluation_id, self._now(), split, verdict))
            except _STORE_ERRORS:
                self._verifications_ok = False
                _LOG.warning('Verification telemetry is incomplete from now on')

    def sample(self) -> None:
        """Take one GPU point sample now (outside the store lock)."""
        if self._gpu is None:
            return
        reading = self._gpu.read()
        with self._lock:
            self._hardware.add(reading)

    def tick(self) -> None:
        with self._lock:
            if not self._closed:
                self._publish(final=False)

    def _publish(self, *, final: bool) -> None:
        now = self._now()
        if now <= self._run_window_end:
            return
        if self._gpu is not None:
            try:
                summary = self._hardware.summary(self.run_id, f'hardware-{self._summaries + 1}', self._last_tick,
                                                 now, self._gpu.gpu_index)
                if summary is not None:
                    self._summaries += 1
                    self._store.record_hardware(summary)
            except _STORE_ERRORS:
                _LOG.warning('A hardware telemetry summary was not stored')
        self._last_tick = now
        if self._gpu_ok and now > self._reserved_until:
            try:
                self._segments += 1
                self._store.record_gpu_interval(
                    GpuInterval(self.run_id, f'reservation-{self._segments}', self._reserved_until, now))
                self._reserved_until = now
            except _STORE_ERRORS:
                self._gpu_ok = False
                _LOG.warning('GPU reservation telemetry is incomplete from now on')
        coverage = {'requests_complete': self._requests_ok, 'gpu_complete': self._gpu_ok,
                    'verifications_complete': self._verifications_ok}
        for label in _ROLLING:
            width = WINDOW_WIDTHS[label]
            last = self._window_ends[label]
            if now - last >= 0.98 * width or (final and now > last):
                self._window(MetricWindow(self.run_id, label, max(last, now - width), now, self._wall(), **coverage))
                self._window_ends[label] = now
        self._window(MetricWindow(self.run_id, 'run', 0, now, self._wall(), **coverage))
        self._run_window_end = now

    def _window(self, window: MetricWindow) -> None:
        try:
            self._store.record_window(window)
        except _STORE_ERRORS:
            _LOG.warning('A metric window was not stored')

    def _loop(self) -> None:
        while not self._stop.wait(self._sample_seconds):
            try:
                self.sample()
                if self._now() - self._last_tick >= self._tick_seconds:
                    self.tick()
            except Exception:
                _LOG.exception('Telemetry sampling failed; the run continues without it')

    def start(self) -> RunTelemetry:
        """Sample the GPU and publish windows from a background supervisor thread."""
        if self._thread is not None:
            raise ValueError('telemetry is already running')
        self.sample()
        self._thread = Thread(target=self._loop, name='run-telemetry', daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        """Stop sampling and publish the final reservation segment and windows."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self._sample_seconds + 10)
        with self._lock:
            if self._closed:
                return
            self._publish(final=True)
            self._closed = True

    def __enter__(self) -> RunTelemetry:
        return self

    def __exit__(self, *_) -> None:
        self.close()
