"""Run every workload against one loaded engine server and summarize the evidence.

The runner never restarts the server between workloads, so the weights are
loaded once per served configuration. Workloads reuse the bounded synthetic
fixtures and checks of ``inference_probe``: answers are scored exactly, usage
comes from the server, and no prompt or model output is stored.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import statistics
from threading import Event, Thread
import time

from .. import inference_probe as probe
from ..publishers import GpuReading, NvidiaSmi


@dataclass(frozen=True, slots=True)
class Workloads:
    concurrency: tuple[int, ...] = (1, 2, 4, 8)
    repeats: int = 2
    max_tokens: int = 512
    decode_rows: int = 120
    decode_max_tokens: int = 8192
    prefill_blocks: int = 600
    timeout_seconds: float = 300.0

    def __post_init__(self):
        if (not self.concurrency or any(level not in (1, 2, 4, 8) for level in self.concurrency)
                or len(set(self.concurrency)) != len(self.concurrency) or not 1 <= self.repeats <= 3
                or not 1 <= self.max_tokens <= 8192 or not 0 <= self.decode_rows <= 400
                or not 1 <= self.decode_max_tokens <= 8192 or not 0 <= self.prefill_blocks <= 1000
                or not 10 <= self.timeout_seconds <= 600):
            raise ValueError('invalid bounded benchmark workload')


class GpuMonitor:
    """Sample one GPU once per second while a profile runs."""

    def __init__(self, gpu: NvidiaSmi | None, interval: float = 1.0):
        self._gpu = gpu
        self._interval = interval
        self._stop = Event()
        self._thread: Thread | None = None
        self.readings: list[GpuReading] = []

    def __enter__(self) -> GpuMonitor:
        if self._gpu is not None and self._gpu.available:
            self._thread = Thread(target=self._loop, name='bench-gpu', daemon=True)
            self._thread.start()
        return self

    def _loop(self) -> None:
        while True:
            reading = self._gpu.read()
            if reading is not None:
                self.readings.append(reading)
            if self._stop.wait(self._interval):
                return

    def __exit__(self, *_) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)

    def summary(self) -> dict:
        def values(field):
            return [getattr(reading, field) for reading in self.readings if getattr(reading, field) is not None]

        memory, utilization, power = values('memory_used_mib'), values('utilization_percent'), values('power_w')
        return {'samples': len(self.readings), 'source': 'nvidia-smi point samples, 1 s',
                'memory_used_max_mib': max(memory) if memory else None,
                'utilization_mean_percent': statistics.fmean(utilization) if utilization else None,
                'power_mean_w': statistics.fmean(power) if power else None,
                'power_max_w': max(power) if power else None}


def _decode_rate(result: dict) -> float | None:
    """Server-reported output tokens over the streamed output window of one request."""
    tokens, first, last = result.get('completion_tokens'), result.get('first_output_event_s'), result.get('last_output_event_s')
    if tokens is None or first is None or last is None or last <= first or tokens < 2:
        return None
    return (tokens - 1) / (last - first)


def _median(values):
    present = [value for value in values if value is not None]
    return statistics.median(present) if present else None


def run_workloads(url: str, model: str, workloads: Workloads = Workloads(), *, gpu: NvidiaSmi | None = None,
                  api_key: str | None = None, log=print) -> dict:
    """Run the full workload set against an already loaded server."""
    client = probe.Client(url, workloads.timeout_seconds, api_key)
    report = {'workloads': asdict(workloads), 'trials': {}}
    with GpuMonitor(gpu) as monitor:
        started = time.monotonic()
        cold = probe.run_one(client, model, probe.fixture(990_000), workloads.max_tokens)
        report['cold_request'] = cold
        log(f'    cold request: {cold["status"]}, first output {cold.get("first_output_event_s")} s')
        warmup = [probe.run_one(client, model, probe.fixture(991_000 + index), workloads.max_tokens)
                  for index in range(3)]
        report['warmup'] = warmup
        if not all(item['status'] == 'ok' and item['correct'] and item['completion_tokens'] is not None
                   for item in warmup):
            report['blocked'] = 'warmup protocol, usage or quality failure'
            report['gpu'] = monitor.summary()
            report['summary'] = summarize(report)
            return report
        sweep = []
        for repeat in range(workloads.repeats):
            levels = workloads.concurrency[repeat % len(workloads.concurrency):] + \
                workloads.concurrency[:repeat % len(workloads.concurrency)]
            for level in levels:
                result = probe.trial(client, model, level, repeat, workloads.max_tokens, 0)
                log(f'    concurrency {level}, repeat {repeat + 1}: {result["valid"]}/{result["requests"]} valid, '
                    f'{_format(result["aggregate_reported_completion_tps"])} tok/s')
                sweep.append(result)
        report['trials']['sweep'] = sweep
        if workloads.decode_rows:
            decode = [probe.run_one(client, model, probe.fixture(992_000 + index, 0, workloads.decode_rows),
                                    workloads.decode_max_tokens) for index in range(2)]
            report['trials']['decode'] = decode
            log(f'    single-stream decode: {_format(_median(_decode_rate(item) for item in decode))} tok/s')
        if workloads.prefill_blocks:
            prefill = [probe.run_one(client, model, probe.fixture(993_000 + index * 3, workloads.prefill_blocks),
                                     workloads.max_tokens) for index in range(2)]
            report['trials']['prefill'] = prefill
            log(f'    long prompt: first output after {_format(_median(item["first_output_event_s"] for item in prefill))} s')
        report['wall_seconds'] = time.monotonic() - started
    report['gpu'] = monitor.summary()
    report['summary'] = summarize(report)
    return report


def _format(value) -> str:
    return '–' if value is None else f'{value:.1f}'


def summarize(report: dict) -> dict:
    """Comparable headline numbers; missing evidence stays ``None``."""
    sweep = report.get('trials', {}).get('sweep', [])
    requests = [item for trial in sweep for item in trial['results']]
    requests += report.get('trials', {}).get('decode', []) + report.get('trials', {}).get('prefill', [])
    by_level = {}
    for trial in sweep:
        by_level.setdefault(trial['concurrency'], []).append(trial)
    decode = report.get('trials', {}).get('decode', [])
    prefill = report.get('trials', {}).get('prefill', [])
    return {
        'blocked': report.get('blocked'),
        'requests': len(requests),
        'valid': sum(bool(item.get('correct')) for item in requests),
        'errors': sum(item.get('status') != 'ok' for item in requests),
        'cold_first_output_s': report.get('cold_request', {}).get('first_output_event_s'),
        'single_stream_decode_tps': _median(_decode_rate(item) for item in decode),
        'decode_completion_tokens': _median(item.get('completion_tokens') for item in decode),
        'decode_reasoning_chars': _median(item.get('reasoning_chars') for item in decode),
        'reasoning_chars_total': sum(item.get('reasoning_chars') or 0 for item in requests),
        'long_prompt_first_output_s': _median(item.get('first_output_event_s') for item in prefill),
        'long_prompt_tokens': _median(item.get('prompt_tokens') for item in prefill),
        'aggregate_tps_by_concurrency': {
            str(level): _median(trial['aggregate_reported_completion_tps'] for trial in trials)
            for level, trials in sorted(by_level.items())},
        'p95_request_s_by_concurrency': {
            str(level): _median(trial['p95_request_wall_s'] for trial in trials)
            for level, trials in sorted(by_level.items())},
        'gpu_memory_max_mib': report.get('gpu', {}).get('memory_used_max_mib'),
        'gpu_power_mean_w': report.get('gpu', {}).get('power_mean_w'),
    }
