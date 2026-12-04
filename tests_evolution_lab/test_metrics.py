import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, asdict, replace
from pathlib import Path

from evolution_lab.evaluation import Split, Verdict
from evolution_lab.metrics import (
    GpuInterval,
    MetricError,
    MetricStore,
    MetricWindow,
    RequestMeasurement,
    RequestOutcome,
    TokenPoint,
    VerificationMeasurement,
    project_window,
)


def request(request_id, *, worker_id='worker-a', run_id='run-a', **changes):
    fields = dict(enqueued_s=0, started_s=1, finished_s=7,
                  outcome=RequestOutcome.COMPLETED, accepted_output_tokens=60)
    return RequestMeasurement(run_id, request_id, worker_id, **(fields | changes))


def marker(*, start_s=0, end_s=10, ts=1_000, label='run', **changes):
    fields = dict(requests_complete=True, gpu_complete=False, verifications_complete=False)
    return MetricWindow('run-a', label, start_s, end_s, ts, **(fields | changes))


def by_name(samples):
    return {entry.metric: entry for entry in samples}


class MetricProjectionTests(unittest.TestCase):
    def test_aggregate_uses_shared_wall_time_including_failed_attempt_cost(self):
        rows = (request('one', prompt_tokens=15, cached_prompt_tokens=0, ttft_s=.5),
                request('two', worker_id='worker-b', finished_s=9, prompt_tokens=5,
                        cached_prompt_tokens=4, outcome=RequestOutcome.ERROR))
        result = by_name(project_window(marker(), requests=rows))
        self.assertEqual(result['aggregate_output_tokens_per_s'].value, 12)
        self.assertEqual(result['accepted_output_tokens'].value, 120)
        self.assertEqual(result['prompt_tokens'].value, 20)
        self.assertEqual(result['cached_prompt_tokens'].value, 4)
        self.assertEqual(result['request_errors'].value, 1)
        self.assertEqual(result['request_latency_p95_s'].value, 8)
        self.assertEqual(result['ttft_p95_s'].value, .5)
        self.assertEqual(result['ttft_measurements'].value, 1)
        self.assertIsNone(result['tpot_p50_s'].value)
        self.assertIsNone(result['server_decode_p50_tokens_per_s'].value)

    def test_cross_window_requires_token_time_evidence(self):
        spanning = request('spanning', started_s=2, finished_s=9, accepted_output_tokens=20)
        window = marker(start_s=4, end_s=8, label='5m')
        sample = by_name(project_window(window, requests=(spanning,)))['aggregate_output_tokens_per_s']
        self.assertIsNone(sample.value)
        self.assertEqual(sample.quality, 'unavailable')
        resolved = replace(spanning, token_points=(TokenPoint(3, 5), TokenPoint(4, 6), TokenPoint(7, 4),
                                                   TokenPoint(8, 5)))
        result = by_name(project_window(window, requests=(resolved,)))
        self.assertEqual(result['accepted_output_tokens'].value, 10)
        self.assertEqual(result['aggregate_output_tokens_per_s'].value, 2.5)
        self.assertEqual(result['requests_finished'].value, 0)
        self.assertEqual(result['prompt_tokens'].value, 0)

    def test_missing_inventory_and_unknown_usage_do_not_look_idle(self):
        incomplete = by_name(project_window(marker(requests_complete=False)))
        self.assertIsNone(incomplete['accepted_output_tokens'].value)
        self.assertIsNone(incomplete['requests_finished'].value)
        unknown = by_name(project_window(marker(), requests=(request('unknown', accepted_output_tokens=None),)))
        self.assertIsNone(unknown['aggregate_output_tokens_per_s'].value)
        self.assertEqual(unknown['requests_finished'].value, 1)
        observed_idle = by_name(project_window(marker()))
        self.assertEqual(observed_idle['aggregate_output_tokens_per_s'].value, 0)
        self.assertEqual(observed_idle['aggregate_output_tokens_per_s'].quality, 'observed')

    def test_queue_time_and_outcomes_distinguish_aborted_and_timed_out_requests(self):
        rows = (request('cancel', worker_id=None, started_s=None, finished_s=5,
                        outcome=RequestOutcome.CANCELLED, accepted_output_tokens=None),
                request('timeout', enqueued_s=1, started_s=3, finished_s=8,
                        accepted_output_tokens=0, outcome=RequestOutcome.TIMED_OUT))
        result = by_name(project_window(marker(), requests=rows))
        self.assertEqual(result['request_cancelled'].value, 1)
        self.assertEqual(result['request_timeouts'].value, 1)
        self.assertEqual(result['request_errors'].value, 0)
        self.assertEqual(result['queue_time_p95_s'].value, 5)
        self.assertEqual(result['queue_time_p50_s'].value, 2)
        self.assertEqual(result['request_latency_p95_s'].value, 5)

    def test_gpu_efficiency_uses_clipped_union_and_independent_passes(self):
        intervals = (GpuInterval('run-a', 'gpu-a', 0, 6), GpuInterval('run-a', 'gpu-b', 2, 8),
                     GpuInterval('run-a', 'gpu-c', 9, 20))
        verifications = (VerificationMeasurement('run-a', 'pass', 4, Split.TRAIN, Verdict.PASS),
                         VerificationMeasurement('run-a', 'fail', 5, Split.VALIDATION, Verdict.FAIL),
                         VerificationMeasurement('run-a', 'invalid', 6, Split.TRAIN, Verdict.INVALID_OBSERVATION),
                         VerificationMeasurement('run-a', 'outside', 11, Split.TRAIN, Verdict.PASS))
        window = marker(start_s=3, label='5m', gpu_complete=True, verifications_complete=True)
        result = by_name(project_window(window, gpu_intervals=intervals, verifications=verifications))
        self.assertEqual(result['gpu_seconds'].value, 6)
        self.assertAlmostEqual(result['gpu_hours'].value, 6 / 3600)
        self.assertEqual(result['verified_successes'].value, 1)
        self.assertAlmostEqual(result['verified_tasks_per_gpu_hour'].value, 600)
        unknown_gpu = by_name(project_window(replace(window, gpu_complete=False), gpu_intervals=intervals,
                                            verifications=verifications))
        self.assertIsNone(unknown_gpu['gpu_hours'].value)
        self.assertIsNone(unknown_gpu['verified_tasks_per_gpu_hour'].value)
        idle = by_name(project_window(window))
        self.assertEqual(idle['gpu_hours'].value, 0)
        self.assertIsNone(idle['verified_tasks_per_gpu_hour'].value)

    def test_api_projection_distinguishes_stale_and_unavailable(self):
        row = request('one', server_decode_tokens_per_s=25, tpot_s=.01)
        samples = by_name(project_window(marker(stale=True), requests=(row,)))
        sample = samples['server_decode_p50_tokens_per_s']
        self.assertEqual(asdict(sample), {
            'ts': 1_000, 'run_id': 'run-a', 'scope': 'run', 'worker_id': None,
            'metric': 'server_decode_p50_tokens_per_s', 'value': 25,
            'unit': 'tokens/s', 'source': 'engine_reported', 'window': 'run', 'quality': 'stale',
        })
        self.assertEqual(samples['ttft_p50_s'].quality, 'unavailable')
        self.assertEqual(samples['tpot_p50_s'].value, .01)
        json.dumps(asdict(sample), allow_nan=False)

    def test_records_validate_sources_and_bounds(self):
        valid = request('one')
        with self.assertRaises(FrozenInstanceError):
            valid.finished_s = 9
        for kwargs in ({'accepted_output_tokens': True}, {'started_s': 8}, {'ttft_s': float('nan')},
                       {'accepted_output_tokens': 1, 'token_points': (TokenPoint(4, 2),)},
                       {'token_points': (TokenPoint(9, 60),)}, {'cached_prompt_tokens': 2, 'prompt_tokens': 1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(MetricError):
                request('one', **kwargs)
        with self.assertRaises(MetricError):
            VerificationMeasurement('run-a', 'secret', 3, Split.LOCKED_HOLDOUT, Verdict.PASS)
        with self.assertRaises(MetricError):
            project_window(marker(), requests=(request('one', run_id='other-run'),))
        with self.assertRaises(MetricError):
            project_window(marker(), requests=(request('duplicate'), request('duplicate')))


class MetricStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'metrics.sqlite'

    def test_durable_idempotent_ingestion_and_immutable_windows(self):
        store = MetricStore(self.path)
        record = request('one')
        store.record_request(record)
        store.record_request(record)
        with self.assertRaises(MetricError):
            store.record_request(replace(record, accepted_output_tokens=200))
        first = marker()
        store.record_window(first)
        store.record_request(request('late'))
        store.record_window(first)
        with self.assertRaises(MetricError):
            store.record_window(replace(first, stale=True))
        store.record_window(marker(end_s=15, ts=1_005))
        persisted = MetricStore(self.path)
        rates = [(item.ts, item.value) for item in persisted.samples('run-a')
                 if item.metric == 'aggregate_output_tokens_per_s']
        self.assertEqual(rates, [(1_000, 6), (1_005, 8)])
        self.assertEqual(persisted.samples('run-a', '5m'), ())
        self.assertEqual(persisted.samples('other-run'), ())
        self.assertEqual(by_name(persisted.samples('run-a', limit=1))['aggregate_output_tokens_per_s'].value, 8)

    def test_parallel_replay_and_caps_fail_closed(self):
        store = MetricStore(self.path, max_records=12, max_run_records=5)
        row = request('same')
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(store.record_request, [row] * 8))
        for index in range(3):
            store.record_request(request(f'extra-{index}'))
        store.record_window(marker())
        with self.assertRaises(MetricError):
            store.record_request(request('full'))
        self.assertEqual(by_name(store.samples('run-a'))['requests_finished'].value, 4)

    def test_foreign_database_is_not_rewritten(self):
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE unrelated(example INTEGER)')
        with self.assertRaises(MetricError):
            MetricStore(self.path)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 0)
