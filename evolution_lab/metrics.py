"""Measured request, GPU interval, hardware and verifier evidence for the operator API."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Literal

from .evaluation import Split, Verdict
from .run_manifest import MAX_SAFE_INTEGER


WindowLabel = Literal['5m', '15m', '1h', 'run']
MetricQuality = Literal['observed', 'estimated', 'stale', 'unavailable']
WINDOW_WIDTHS = {'5m': 300, '15m': 900, '1h': 3600, 'run': None}
IDENTIFIER = re.compile(r'[A-Za-z0-9_.-]{1,128}')
MAX_OFFSET_S = 2**32
MAX_TIMESTAMP_S = 2**40
MAX_HISTORY_WINDOWS = 60
APPLICATION_ID = 0x454C4D54
SCHEMA_VERSION = 1


class MetricError(ValueError):
    """Rejected metric evidence or archive operation."""


class RequestOutcome(str, Enum):
    COMPLETED = 'completed'
    ERROR = 'error'
    CANCELLED = 'cancelled'
    TIMED_OUT = 'timed_out'


def _identifier(value, label):
    if type(value) is not str or IDENTIFIER.fullmatch(value) is None:
        raise MetricError(f'invalid {label}')


def _number(value, label, maximum=MAX_OFFSET_S):
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        raise MetricError(f'invalid {label}')


def _integer(value, label, *, minimum=0, maximum=MAX_SAFE_INTEGER):
    if type(value) is not int or not minimum <= value <= maximum:
        raise MetricError(f'invalid {label}')


@dataclass(frozen=True, slots=True)
class TokenPoint:
    """An exact count accepted at one monotonic offset, not a prorated batch."""

    at_s: float
    count: int

    def __post_init__(self):
        _number(self.at_s, 'token offset')
        _integer(self.count, 'accepted token count', minimum=1)


@dataclass(frozen=True, slots=True)
class RequestMeasurement:
    run_id: str
    request_id: str
    worker_id: str | None
    enqueued_s: float
    started_s: float | None
    finished_s: float
    outcome: RequestOutcome
    accepted_output_tokens: int | None = None
    prompt_tokens: int | None = None
    cached_prompt_tokens: int | None = None
    ttft_s: float | None = None
    tpot_s: float | None = None
    server_decode_tokens_per_s: float | None = None
    token_points: tuple[TokenPoint, ...] | None = None

    def __post_init__(self):
        _identifier(self.run_id, 'run ID')
        _identifier(self.request_id, 'request ID')
        if self.worker_id is not None:
            _identifier(self.worker_id, 'worker ID')
        if not isinstance(self.outcome, RequestOutcome):
            raise MetricError('invalid request outcome')
        _number(self.enqueued_s, 'queue offset')
        _number(self.finished_s, 'finish offset')
        if self.finished_s < self.enqueued_s:
            raise MetricError('finish offset precedes queue entry')
        for value in (self.accepted_output_tokens, self.prompt_tokens, self.cached_prompt_tokens):
            if value is not None:
                _integer(value, 'reported token count')
        if (self.cached_prompt_tokens is not None and self.prompt_tokens is not None
                and self.cached_prompt_tokens > self.prompt_tokens):
            raise MetricError('cached prompt count exceeds total prompt count')
        if self.started_s is None:
            if (self.outcome is RequestOutcome.COMPLETED
                    or any(value is not None for value in (self.ttft_s, self.tpot_s, self.server_decode_tokens_per_s))
                    or any(value not in (None, 0) for value in (self.accepted_output_tokens,
                                                               self.prompt_tokens, self.cached_prompt_tokens))):
                raise MetricError('request that never started has inference measurements')
        else:
            _number(self.started_s, 'start offset')
            if not self.enqueued_s <= self.started_s < self.finished_s:
                raise MetricError('request start lies outside its execution interval')
            duration = self.finished_s - self.started_s
            for value in (self.ttft_s, self.tpot_s):
                if value is not None:
                    _number(value, 'observed token timing', duration)
            if self.server_decode_tokens_per_s is not None:
                _number(self.server_decode_tokens_per_s, 'server decode rate')
        if self.token_points is not None:
            self._validate_token_points()

    def _validate_token_points(self):
        points = self.token_points
        if type(points) is not tuple:
            raise MetricError('invalid token point sequence')
        previous = -1
        for point in points:
            if (type(point) is not TokenPoint or self.started_s is None
                    or not self.started_s <= point.at_s < self.finished_s or point.at_s <= previous):
                raise MetricError('token points must be ordered within the request interval')
            previous = point.at_s
        total = sum(point.count for point in points)
        _integer(total, 'total of timestamped tokens')
        if self.accepted_output_tokens is not None and self.accepted_output_tokens != total:
            raise MetricError('token points do not account for the reported total')


@dataclass(frozen=True, slots=True)
class GpuInterval:
    """Observed reservation or occupation interval for the run's single GPU."""

    run_id: str
    interval_id: str
    start_s: float
    end_s: float

    def __post_init__(self):
        _identifier(self.run_id, 'run ID')
        _identifier(self.interval_id, 'GPU interval ID')
        _number(self.start_s, 'GPU interval start')
        _number(self.end_s, 'GPU interval end')
        if self.end_s <= self.start_s:
            raise MetricError('GPU interval must advance')


@dataclass(frozen=True, slots=True)
class VerificationMeasurement:
    """Only a trusted verifier publisher supplies these records."""

    run_id: str
    evaluation_id: str
    verified_s: float
    split: Split
    verdict: Verdict

    def __post_init__(self):
        _identifier(self.run_id, 'run ID')
        _identifier(self.evaluation_id, 'evaluation ID')
        _number(self.verified_s, 'verification offset')
        if self.split not in (Split.TRAIN, Split.VALIDATION) or not isinstance(self.verdict, Verdict):
            raise MetricError('only released independent verification enters metric evidence')


MAX_GPU_INDEX = 63
MAX_HARDWARE_SAMPLES = 100_000
_HARDWARE_BOUNDS = {
    'utilization_mean_percent': 100, 'utilization_max_percent': 100,
    'memory_used_max_mib': 2**24, 'memory_total_mib': 2**24,
    'temperature_max_c': 200, 'power_mean_w': 10_000, 'power_max_w': 10_000,
}


@dataclass(frozen=True, slots=True)
class HardwareSummary:
    """Point samples of the run's GPU, aggregated over one supervisor interval.

    A field is ``None`` unless every point sample in the interval reported it.
    Maxima are maxima of point samples, not device peaks.
    """

    run_id: str
    summary_id: str
    start_s: float
    end_s: float
    gpu_index: int
    samples: int
    utilization_mean_percent: float | None = None
    utilization_max_percent: float | None = None
    memory_used_max_mib: float | None = None
    memory_total_mib: float | None = None
    temperature_max_c: float | None = None
    power_mean_w: float | None = None
    power_max_w: float | None = None

    def __post_init__(self):
        _identifier(self.run_id, 'run ID')
        _identifier(self.summary_id, 'hardware summary ID')
        _number(self.start_s, 'hardware interval start')
        _number(self.end_s, 'hardware interval end')
        if self.end_s < self.start_s:
            raise MetricError('hardware interval must not run backwards')
        _integer(self.gpu_index, 'GPU index', maximum=MAX_GPU_INDEX)
        _integer(self.samples, 'hardware sample count', minimum=1, maximum=MAX_HARDWARE_SAMPLES)
        for name, maximum in _HARDWARE_BOUNDS.items():
            value = getattr(self, name)
            if value is not None:
                _number(value, name.replace('_', ' '), maximum)
        for mean, peak in (('utilization_mean_percent', 'utilization_max_percent'), ('power_mean_w', 'power_max_w')):
            if (getattr(self, mean) is None) != (getattr(self, peak) is None) or (
                    getattr(self, mean) is not None and getattr(self, mean) > getattr(self, peak)):
                raise MetricError('hardware mean and maximum disagree')
        if (self.memory_used_max_mib is not None and self.memory_total_mib is not None
                and self.memory_used_max_mib > self.memory_total_mib):
            raise MetricError('used GPU memory exceeds total GPU memory')


@dataclass(frozen=True, slots=True)
class MetricWindow:
    run_id: str
    window: WindowLabel
    start_s: float
    end_s: float
    ts: float
    requests_complete: bool = False
    gpu_complete: bool = False
    verifications_complete: bool = False
    stale: bool = False

    def __post_init__(self):
        _identifier(self.run_id, 'run ID')
        if type(self.window) is not str or self.window not in WINDOW_WIDTHS:
            raise MetricError('invalid metric window label')
        _number(self.start_s, 'metric window start')
        _number(self.end_s, 'metric window end')
        _number(self.ts, 'metric sample timestamp', MAX_TIMESTAMP_S)
        if self.end_s <= self.start_s:
            raise MetricError('metric window must advance')
        width = WINDOW_WIDTHS[self.window]
        if (width is None and self.start_s != 0) or (width is not None and self.end_s - self.start_s > width):
            raise MetricError('metric window exceeds its label bounds')
        if any(type(flag) is not bool for flag in (self.requests_complete, self.gpu_complete,
                                                   self.verifications_complete, self.stale)):
            raise MetricError('invalid metric coverage or freshness evidence')


@dataclass(frozen=True, slots=True)
class MetricSample:
    ts: float
    run_id: str
    scope: str
    worker_id: str | None
    metric: str
    value: int | float | None
    unit: str
    source: str
    window: WindowLabel
    quality: MetricQuality


def _check_records(rows, expected_type, key, run_id):
    ids = set()
    for row in rows:
        if type(row) is not expected_type or row.run_id != run_id or getattr(row, key) in ids:
            raise MetricError('invalid, foreign or duplicate metric evidence')
        ids.add(getattr(row, key))


def _in_window(window, at):
    return window.start_s <= at < window.end_s


def _accepted_in_window(window, requests):
    if not window.requests_complete:
        return None
    total = 0
    for request in requests:
        start = request.started_s
        if start is None or start >= window.end_s or request.finished_s <= window.start_s:
            continue
        if request.token_points is not None:
            total += sum(point.count for point in request.token_points if _in_window(window, point.at_s))
        elif request.accepted_output_tokens == 0:
            continue
        elif (request.accepted_output_tokens is not None and start >= window.start_s
                and request.finished_s <= window.end_s):
            total += request.accepted_output_tokens
        else:
            return None
    return total if total <= MAX_SAFE_INTEGER else None


def _finished_cost(requests, field):
    total = 0
    for request in requests:
        if request.started_s is None:
            continue
        count = getattr(request, field)
        if count is None:
            return None
        total += count
    return total if total <= MAX_SAFE_INTEGER else None


def _gpu_seconds(window, intervals):
    if not window.gpu_complete:
        return None
    cursor = window.start_s
    spans = []
    for interval in sorted(intervals, key=lambda row: row.start_s):
        start = max(cursor, interval.start_s)
        end = min(window.end_s, interval.end_s)
        if end > start:
            spans.append(end - start)
            cursor = end
    return math.fsum(spans)


def _rate(numerator, denominator):
    if numerator is None or not denominator:
        return None
    ratio = numerator / denominator
    return ratio if math.isfinite(ratio) else None


def _quantile(values, fraction):
    return values[math.ceil(fraction * len(values)) - 1] if values else None


def _hardware_samples(window, summaries):
    """Combine the point-sample summaries that ended inside the window."""
    rows = sorted((row for row in summaries if window.start_s < row.end_s <= window.end_s), key=lambda row: row.end_s)

    def present(field):
        return [row for row in rows if getattr(row, field) is not None]

    def weighted(field):
        values = present(field)
        total = sum(row.samples for row in values)
        return math.fsum(getattr(row, field) * row.samples for row in values) / total if total else None

    def peak(field):
        values = present(field)
        return max(getattr(row, field) for row in values) if values else None

    latest = present('memory_total_mib')
    return (
        ('gpu_hardware_samples', sum(row.samples for row in rows) or None, 'samples'),
        ('gpu_utilization_mean_percent', weighted('utilization_mean_percent'), '%'),
        ('gpu_utilization_max_percent', peak('utilization_max_percent'), '%'),
        ('gpu_memory_used_max_mib', peak('memory_used_max_mib'), 'MiB'),
        ('gpu_memory_total_mib', latest[-1].memory_total_mib if latest else None, 'MiB'),
        ('gpu_temperature_max_c', peak('temperature_max_c'), 'C'),
        ('gpu_power_mean_w', weighted('power_mean_w'), 'W'),
        ('gpu_power_max_w', peak('power_max_w'), 'W'),
    )


def project_window(window: MetricWindow, *, requests: tuple[RequestMeasurement, ...] = (),
                   gpu_intervals: tuple[GpuInterval, ...] = (),
                   verifications: tuple[VerificationMeasurement, ...] = (),
                   hardware: tuple[HardwareSummary, ...] = ()) -> tuple[MetricSample, ...]:
    """Derive operator samples from explicit coverage and monotonic intervals."""
    if type(window) is not MetricWindow:
        raise MetricError('invalid metric window record')
    _check_records(requests, RequestMeasurement, 'request_id', window.run_id)
    _check_records(gpu_intervals, GpuInterval, 'interval_id', window.run_id)
    _check_records(verifications, VerificationMeasurement, 'evaluation_id', window.run_id)
    _check_records(hardware, HardwareSummary, 'summary_id', window.run_id)
    samples = []

    def add(metric, value, unit, source):
        quality = 'unavailable' if value is None else 'stale' if window.stale else 'observed'
        samples.append(MetricSample(window.ts, window.run_id, 'run', None, metric, value,
                                    unit, source, window.window, quality))

    def distribution(metric, unit, values, source):
        ordered = sorted(value for value in values if value is not None)
        for rank, fraction in (('p50', .50), ('p95', .95)):
            suffix = 'tokens_per_s' if unit == 'tokens/s' else 's'
            add(f'{metric}_{rank}_{suffix}', _quantile(ordered, fraction), unit, source)
        if metric in ('ttft', 'tpot', 'server_decode'):
            add(f'{metric}_measurements', len(ordered) if window.requests_complete else None, 'requests', source)

    finished = tuple(row for row in requests if _in_window(window, row.finished_s))
    measured = finished if window.requests_complete else ()
    started = tuple(row for row in measured if row.started_s is not None)
    accepted = _accepted_in_window(window, requests)
    duration = window.end_s - window.start_s
    add('window_seconds', duration, 's', 'monotonic_run_clock')
    add('accepted_output_tokens', accepted, 'tokens', 'accepted_token_accounting')
    add('aggregate_output_tokens_per_s', _rate(accepted, duration), 'tokens/s', 'accepted_token_accounting')
    for field in ('prompt_tokens', 'cached_prompt_tokens'):
        add(field, _finished_cost(measured, field) if window.requests_complete else None,
            'tokens', 'finished_request_accounting')
    add('requests_finished', len(measured) if window.requests_complete else None,
        'requests', 'trusted_request_telemetry')
    for metric, outcome in (('request_errors', RequestOutcome.ERROR), ('request_cancelled', RequestOutcome.CANCELLED),
                            ('request_timeouts', RequestOutcome.TIMED_OUT)):
        count = sum(row.outcome is outcome for row in measured) if window.requests_complete else None
        add(metric, count, 'requests', 'trusted_request_telemetry')
    distribution('request_latency', 's', (row.finished_s - row.started_s for row in started), 'monotonic_run_clock')
    queue_times = ((row.finished_s if row.started_s is None else row.started_s) - row.enqueued_s for row in measured)
    distribution('queue_time', 's', queue_times, 'monotonic_run_clock')
    distribution('ttft', 's', (row.ttft_s for row in started), 'trusted_request_telemetry')
    distribution('tpot', 's', (row.tpot_s for row in started), 'trusted_request_telemetry')
    distribution('server_decode', 'tokens/s', (row.server_decode_tokens_per_s for row in started), 'engine_reported')

    gpu_seconds = _gpu_seconds(window, gpu_intervals)
    gpu_hours = None if gpu_seconds is None else gpu_seconds / 3600
    successes = None
    if window.verifications_complete:
        successes = sum(row.verdict is Verdict.PASS and _in_window(window, row.verified_s) for row in verifications)
    add('gpu_seconds', gpu_seconds, 's', 'gpu_interval_evidence')
    add('gpu_hours', gpu_hours, 'h', 'gpu_interval_evidence')
    add('verified_successes', successes, 'tasks', 'independent_verifier')
    add('verified_tasks_per_gpu_hour', _rate(successes, gpu_hours), 'tasks/GPU-h', 'verifier_and_gpu_intervals')
    for metric, value, unit in _hardware_samples(window, hardware):
        add(metric, value, unit, 'nvidia_smi_point_samples')
    return tuple(samples)


def _encode(record):
    return json.dumps(record, sort_keys=True, separators=(',', ':'), allow_nan=False, default=lambda value: value.value)


def _decode_request(data):
    points = data['token_points']
    data['token_points'] = None if points is None else tuple(TokenPoint(**item) for item in points)
    data['outcome'] = RequestOutcome(data['outcome'])
    return RequestMeasurement(**data)


def _decode_verification(data):
    data['split'] = Split(data['split'])
    data['verdict'] = Verdict(data['verdict'])
    return VerificationMeasurement(**data)


class MetricStore:
    """Append-only metric evidence and immutable window projections in SQLite."""

    def __init__(self, path: str | Path, *, max_records: int | None = None,
                 max_run_records: int | None = None, max_bytes: int | None = None):
        """Open the store. Each cap is optional; ``None`` (the default) means unlimited."""
        self.path = str(path)
        if not self.path or self.path == ':memory:':
            raise MetricError('a durable metric archive file is required')
        for value, label in ((max_records, 'archive record cap'), (max_run_records, 'run record cap'),
                             (max_bytes, 'archive byte cap')):
            if value is not None:
                _integer(value, label, minimum=1)
        self._max_records = max_records
        self._max_run_records = max_run_records
        self._max_bytes = max_bytes
        with self._transaction(write=True) as db:
            application_id = db.execute('PRAGMA application_id').fetchone()[0]
            schema_version = db.execute('PRAGMA user_version').fetchone()[0]
            if (application_id, schema_version) == (APPLICATION_ID, SCHEMA_VERSION):
                return
            existing = db.execute("SELECT 1 FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' LIMIT 1").fetchone()
            if application_id or schema_version or existing:
                raise MetricError('foreign or unsupported metric archive schema')
            db.execute('''CREATE TABLE metric_records (
                run_id TEXT NOT NULL, kind TEXT NOT NULL, record_id TEXT NOT NULL,
                end_s REAL NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY (run_id, kind, record_id)
            )''')
            db.execute('CREATE INDEX metric_history ON metric_records(run_id, kind, end_s DESC)')
            db.execute(f'PRAGMA application_id={APPLICATION_ID}')
            db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')

    @contextmanager
    def _transaction(self, *, write=False):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        try:
            if not write:
                db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _existing(db, run_id, kind, record_id):
        return db.execute('SELECT body FROM metric_records WHERE run_id=? AND kind=? AND record_id=?',
                          (run_id, kind, record_id)).fetchone()

    def _append(self, db, run_id, kind, record_id, end_s, body):
        if self._max_records is not None or self._max_bytes is not None:
            count, used = db.execute('SELECT count(*), coalesce(sum(length(body)), 0) FROM metric_records').fetchone()
            if ((self._max_records is not None and count >= self._max_records)
                    or (self._max_bytes is not None and used + len(body) > self._max_bytes)):
                raise MetricError('metric archive capacity reached')
        if self._max_run_records is not None:
            run_count = db.execute('SELECT count(*) FROM metric_records WHERE run_id=?', (run_id,)).fetchone()[0]
            if run_count >= self._max_run_records:
                raise MetricError('metric archive capacity reached')
        db.execute('INSERT INTO metric_records VALUES (?,?,?,?,?)', (run_id, kind, record_id, end_s, body))

    def _record(self, evidence, expected_type, kind, key, time_field):
        if type(evidence) is not expected_type:
            raise MetricError('invalid metric evidence type')
        record_id = getattr(evidence, key)
        body = _encode(asdict(evidence))
        with self._transaction(write=True) as db:
            existing = self._existing(db, evidence.run_id, kind, record_id)
            if existing is None:
                self._append(db, evidence.run_id, kind, record_id, getattr(evidence, time_field), body)
            elif existing[0] != body:
                raise MetricError('conflicting immutable metric record')

    def record_request(self, evidence: RequestMeasurement):
        self._record(evidence, RequestMeasurement, 'request', 'request_id', 'finished_s')

    def record_gpu_interval(self, evidence: GpuInterval):
        self._record(evidence, GpuInterval, 'gpu', 'interval_id', 'end_s')

    def record_verification(self, evidence: VerificationMeasurement):
        self._record(evidence, VerificationMeasurement, 'verification', 'evaluation_id', 'verified_s')

    def record_hardware(self, evidence: HardwareSummary):
        self._record(evidence, HardwareSummary, 'hardware', 'summary_id', 'end_s')

    @staticmethod
    def _read_evidence(db, run_id, kind, decoder):
        return tuple(decoder(json.loads(row[0])) for row in db.execute(
            'SELECT body FROM metric_records WHERE run_id=? AND kind=?', (run_id, kind)))

    def record_window(self, window: MetricWindow):
        if type(window) is not MetricWindow:
            raise MetricError('invalid metric window record')
        kind = f'window:{window.window}'
        record_id = float(window.end_s).hex()
        metadata = asdict(window)
        with self._transaction(write=True) as db:
            existing = self._existing(db, window.run_id, kind, record_id)
            if existing is not None:
                if json.loads(existing[0])['metadata'] != metadata:
                    raise MetricError('conflicting immutable metric window')
                return
            requests = self._read_evidence(db, window.run_id, 'request', _decode_request)
            intervals = self._read_evidence(db, window.run_id, 'gpu', lambda item: GpuInterval(**item))
            verifications = self._read_evidence(db, window.run_id, 'verification', _decode_verification)
            hardware = self._read_evidence(db, window.run_id, 'hardware', lambda item: HardwareSummary(**item))
            samples = project_window(window, requests=requests, gpu_intervals=intervals, verifications=verifications,
                                     hardware=hardware)
            body = _encode({'metadata': metadata, 'samples': [asdict(sample) for sample in samples]})
            self._append(db, window.run_id, kind, record_id, window.end_s, body)

    def get_request(self, run_id: str, request_id: str) -> RequestMeasurement | None:
        _identifier(run_id, 'run ID')
        _identifier(request_id, 'request ID')
        with self._transaction() as db:
            record = self._existing(db, run_id, 'request', request_id)
        return None if record is None else _decode_request(json.loads(record[0]))

    def samples(self, run_id: str, window: WindowLabel = 'run', *, limit: int = 12) -> tuple[MetricSample, ...]:
        """Return bounded history in monotonic window order, oldest first."""
        _identifier(run_id, 'run ID')
        if type(window) is not str or window not in WINDOW_WIDTHS:
            raise MetricError('invalid metric window label')
        _integer(limit, 'history window limit', minimum=1, maximum=MAX_HISTORY_WINDOWS)
        with self._transaction() as db:
            records = db.execute('''SELECT body FROM metric_records WHERE run_id=? AND kind=?
                                   ORDER BY end_s DESC LIMIT ?''', (run_id, f'window:{window}', limit)).fetchall()
        return tuple(MetricSample(**sample) for row in reversed(records) for sample in json.loads(row[0])['samples'])
