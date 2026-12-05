import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest

from evolution_lab.agent_fixture_job import AgentFixtureJob, execute_agent_fixture_job
from evolution_lab.benchmarks import CaseRequest, Difficulty, Family, generate_case
from evolution_lab.control import ControlLedger
from evolution_lab.evaluation import Split, Verdict
from evolution_lab.fixture_agent import AgentBudget, AgentEvent
from evolution_lab.metrics import HardwareSummary, MetricError, MetricStore, MetricWindow, project_window
from evolution_lab.provider_protocol import ToolCall
from evolution_lab.publishers import NvidiaSmi, RunTelemetry, parse_nvidia_smi, smi_environment
from evolution_lab.run_manifest import AdmissionBudget, RunManifest
from test_fixture_agent import FixtureModel, MODEL, reply


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class Completed:
    def __init__(self, stdout=b'', returncode=0, stderr=b''):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


class ScriptedSmi:
    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, argv, **options):
        self.calls.append((argv, options))
        output = self.outputs.pop(0)
        if isinstance(output, BaseException):
            raise output
        return output


def gpu(runner):
    return NvidiaSmi('/bin/sh', runner=runner)


def values(samples, label='run'):
    return {sample.metric: (sample.value, sample.quality) for sample in samples if sample.window == label}


class NvidiaSmiTests(unittest.TestCase):
    def test_parser_accepts_one_bounded_line(self):
        reading = parse_nvidia_smi('37, 12000, 32607, 55, 210.31\n')
        self.assertEqual((reading.utilization_percent, reading.memory_used_mib, reading.memory_total_mib,
                          reading.temperature_c, reading.power_w), (37.0, 12000.0, 32607.0, 55.0, 210.31))
        reading = parse_nvidia_smi('12, 100, 200, 40, [N/A]')
        self.assertIsNone(reading.power_w)
        for output in ('', '1, 2, 3, 4', '1, 2, 3, 4, 5\n1, 2, 3, 4, 5', '101, 1, 2, 3, 4', '1, 3, 2, 4, 5',
                       'nan, 1, 2, 3, 4', '-1, 1, 2, 3, 4', 'x, 1, 2, 3, 4', '1, 2, 3, 4, 5' + ' ' * 5000):
            with self.subTest(output=output[:40]):
                self.assertIsNone(parse_nvidia_smi(output))

    def test_reads_one_gpu_without_a_shell(self):
        runner = ScriptedSmi(Completed(b'50, 10, 20, 30, 40\n'), Completed(b'', 9),
                             subprocess.TimeoutExpired('nvidia-smi', 5), OSError('gone'), Completed(b'\xff'))
        smi = NvidiaSmi('/bin/sh', gpu_index=1, runner=runner)
        self.assertEqual(smi.read().utilization_percent, 50.0)
        argv, options = runner.calls[0]
        self.assertEqual(argv[:2], ['/bin/sh', '--id=1'])
        self.assertIn('--format=csv,noheader,nounits', argv)
        self.assertTrue(options['capture_output'])
        self.assertNotIn('shell', options)
        self.assertEqual(options['env'], smi_environment())
        self.assertIsNone(smi.last_error)
        for expected in ('exited with code 9', 'did not answer within 5 s', 'could not run (OSError)',
                         'unexpected line'):
            self.assertIsNone(smi.read())
            self.assertIn(expected, smi.last_error)

    def test_failure_detail_is_one_bounded_line(self):
        smi = gpu(ScriptedSmi(Completed(b'', 6, b'No devices were found\r\nmore\x1b[0m')))
        self.assertIsNone(smi.read())
        self.assertEqual(smi.last_error, 'nvidia-smi exited with code 6: No devices were found')

    def test_windows_environment_keeps_what_programs_need_to_start(self):
        self.assertEqual(smi_environment(windows=False), {'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'})
        environ = {'SYSTEMROOT': 'C:\\Windows', 'windir': 'C:\\Windows', 'Path': 'C:\\Windows\\system32',
                   'SystemDrive': 'C:', 'HF_TOKEN': 'secret', 'USERPROFILE': 'C:\\Users\\b'}
        self.assertEqual(smi_environment(environ, windows=True),
                         {'SystemRoot': 'C:\\Windows', 'windir': 'C:\\Windows', 'SystemDrive': 'C:',
                          'PATH': 'C:\\Windows\\system32', 'LC_ALL': 'C'})

    def test_missing_tool_is_unavailable(self):
        smi = NvidiaSmi('evolution-lab-missing-nvidia-smi')
        self.assertFalse(smi.available)
        self.assertIsNone(smi.read())
        with self.assertRaises(ValueError):
            NvidiaSmi(gpu_index=64)


class HardwareProjectionTests(unittest.TestCase):
    def test_hardware_summaries_combine_point_samples(self):
        window = MetricWindow('run', '5m', 0, 300, 1.0)
        first = HardwareSummary('run', 'h1', 0, 100, 0, 2, 20, 30, 1000, 4000, 50, 100, 120)
        second = HardwareSummary('run', 'h2', 100, 300, 0, 6, 60, 90, 3000, 4000, 70, 200, 260)
        late = HardwareSummary('run', 'h3', 300, 400, 0, 1, 100, 100, 3900, 4000, 90, 300, 300)
        result = values(project_window(window, hardware=(first, second, late)), '5m')
        self.assertEqual(result['gpu_hardware_samples'], (8, 'observed'))
        self.assertEqual(result['gpu_utilization_mean_percent'], (50.0, 'observed'))
        self.assertEqual(result['gpu_utilization_max_percent'], (90, 'observed'))
        self.assertEqual(result['gpu_memory_used_max_mib'], (3000, 'observed'))
        self.assertEqual(result['gpu_temperature_max_c'], (70, 'observed'))
        self.assertEqual(result['gpu_power_mean_w'], (175.0, 'observed'))
        empty = values(project_window(window), '5m')
        self.assertEqual(empty['gpu_utilization_mean_percent'], (None, 'unavailable'))
        self.assertEqual(empty['gpu_hardware_samples'], (None, 'unavailable'))

    def test_summaries_reject_inconsistent_evidence(self):
        for arguments in ((0, 'h', 0, 1, 0, 0), (0, 'h', 0, 1, 0, 1, 50, 40), (0, 'h', 0, 1, 0, 1, 50, None),
                          (0, 'h', 0, 1, 0, 1, None, None, 5, 4), (0, 'h', 2, 1, 0, 1), (0, 'h', 0, 1, 64, 1),
                          (0, 'h', 0, 1, 0, 1, 101, 101)):
            with self.subTest(arguments=arguments), self.assertRaises(MetricError):
                HardwareSummary('run', *arguments[1:])


class RunTelemetryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = MetricStore(self.root / 'metrics.db')
        self.clock = Clock()

    def telemetry(self, store=None, **options):
        return RunTelemetry(store or self.store, 'run', clock=self.clock, wall=lambda: 1_800_000_000.0, **options)

    def turn(self, turn, started, finished, status='completed', prompt=6, completion=4):
        return AgentEvent('turn', turn, started, finished, status, prompt_tokens=prompt, completion_tokens=completion)

    def test_requests_verdicts_reservation_and_hardware_form_one_window(self):
        runner = ScriptedSmi(*(Completed(b'%d, 1000, 4000, 60, 200\n' % value) for value in (40, 80)))
        telemetry = self.telemetry(gpu=gpu(runner))
        observer = telemetry.observer('job-1')
        self.clock.now = 1010.0
        observer.record(self.turn(1, 1005.0, 1010.0))
        observer.record(AgentEvent('tool', 1, 1010.0, 1010.5, 'accepted', step=1, tool='claim'))
        telemetry.sample()
        self.clock.now = 1020.0
        observer.record(self.turn(2, 1012.0, 1020.0, status='deadline_exceeded', completion=None))
        telemetry.sample()
        telemetry.record_verification('job-1', Split.TRAIN, Verdict.PASS)
        telemetry.record_verification('holdout-1', Split.LOCKED_HOLDOUT, Verdict.PASS)
        self.clock.now = 1360.0
        telemetry.close()
        telemetry.close()

        request = self.store.get_request('run', 'job-1.turn-1')
        self.assertEqual((request.started_s, request.finished_s, request.accepted_output_tokens), (5.0, 10.0, 4))
        self.assertEqual(self.store.get_request('run', 'job-1.turn-2').outcome.value, 'timed_out')
        run = values(self.store.samples('run'))
        self.assertEqual(run['requests_finished'], (2, 'observed'))
        self.assertEqual(run['request_timeouts'], (1, 'observed'))
        self.assertEqual(run['accepted_output_tokens'], (4, 'observed'))
        self.assertEqual(run['gpu_seconds'], (360.0, 'observed'))
        self.assertEqual(run['verified_successes'], (1, 'observed'))
        self.assertEqual(run['verified_tasks_per_gpu_hour'], (10.0, 'observed'))
        self.assertEqual(run['gpu_utilization_mean_percent'], (60.0, 'observed'))
        self.assertEqual(run['gpu_utilization_max_percent'], (80.0, 'observed'))
        self.assertEqual(run['gpu_hardware_samples'], (2, 'observed'))
        for label in ('5m', '15m', '1h'):
            self.assertTrue(self.store.samples('run', label), label)

    def test_ticks_publish_each_window_label_at_its_own_cadence(self):
        telemetry = self.telemetry()
        for minute in range(1, 21):
            self.clock.now = 1000.0 + minute * 60
            telemetry.tick()
        counts = {label: len({sample.ts for sample in self.store.samples('run', label, limit=60)})
                  for label in ('5m', '15m', '1h', 'run')}
        windows = {label: len([s for s in self.store.samples('run', label, limit=60) if s.metric == 'window_seconds'])
                   for label in ('5m', '15m', '1h', 'run')}
        self.assertEqual(windows, {'5m': 4, '15m': 1, '1h': 0, 'run': 20})
        self.assertTrue(counts)
        without_gpu = values(self.store.samples('run'))
        self.assertEqual(without_gpu['gpu_utilization_mean_percent'], (None, 'unavailable'))
        self.assertEqual(without_gpu['gpu_seconds'], (1200.0, 'observed'))

    def test_late_request_records_cannot_land_in_a_published_window(self):
        telemetry = self.telemetry()
        observer = telemetry.observer('job')
        self.clock.now = 1300.0
        telemetry.tick()
        observer.record(self.turn(1, 1290.0, 1299.0))
        request = self.store.get_request('run', 'job.turn-1')
        self.assertGreater(request.finished_s, 300.0 - 1e-9)
        self.assertEqual(values(self.store.samples('run'))['requests_finished'], (0, 'observed'))
        self.clock.now = 1400.0
        telemetry.close()
        self.assertEqual(values(self.store.samples('run'))['requests_finished'], (1, 'observed'))

    def test_store_failures_withdraw_coverage_without_raising(self):
        small = MetricStore(self.root / 'small.db', max_run_records=3)
        telemetry = self.telemetry(store=small)
        observer = telemetry.observer('job')
        with self.assertLogs('evolution_lab.publishers', 'WARNING') as logs:
            for turn in range(1, 6):
                self.clock.now = 1000.0 + turn
                observer.record(self.turn(turn, 1000.0 + turn - .5, 1000.0 + turn))
            telemetry.record_verification('job', Split.TRAIN, Verdict.PASS)
            self.clock.now = 1100.0
            telemetry.close()
        self.assertTrue(any('incomplete' in line for line in logs.output))
        self.assertEqual(small.samples('run'), ())
        retry = MetricStore(self.root / 'retry.db', max_run_records=40)
        telemetry = RunTelemetry(retry, 'run', clock=self.clock)
        telemetry._requests_ok = False
        self.clock.now = 1200.0
        telemetry.close()
        self.assertEqual(values(retry.samples('run'))['requests_finished'], (None, 'unavailable'))

    def test_background_sampling_stops_on_close(self):
        runner = ScriptedSmi(*(Completed(b'10, 1, 2, 3, 4\n') for _ in range(400)))
        telemetry = RunTelemetry(self.store, 'run', gpu=gpu(runner), tick_seconds=.05, sample_seconds=.01).start()
        time.sleep(.2)
        telemetry.close()
        calls = len(runner.calls)
        time.sleep(.05)
        self.assertEqual(len(runner.calls), calls)
        self.assertGreater(calls, 2)
        self.assertEqual(values(self.store.samples('run'))['gpu_utilization_mean_percent'][1], 'observed')
        with self.assertRaises(ValueError):
            RunTelemetry(self.store, 'bad id')


class AgentJobTelemetryTests(unittest.TestCase):
    def test_agent_job_publishes_requests_and_its_independent_verdict(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ledger = ControlLedger(root / 'control.db')
            store = MetricStore(root / 'metrics.db')
            case = generate_case(CaseRequest(Family.ISSUE_TRIAGE, Difficulty.L1, 7, Split.TRAIN))
            job = AgentFixtureJob('agent-fixture', case, MODEL, AgentBudget(3, 2, 100, 8, 2))
            manifest = RunManifest('1' * 40, '2' * 64, '3' * 64, '4' * 64, job.sha256, '5' * 64, '6' * 64, 7,
                                   AdmissionBudget(100, 5, 1, 4))
            view = ledger.create('run', manifest=manifest, token_limit=100, step_limit=5, max_jobs=1, wall_seconds=4)
            view = ledger.preflight('run', expected_revision=view['revision'], report_ref='7' * 64, passed=True)
            ledger.command('run', command_id='start', actor='reviewer', action='start',
                           expected_revision=view['revision'], reason='Approved synthetic fixture')
            assignee = dict(case.public_task.inputs)['assignee']
            provider = FixtureModel(reply(calls=(ToolCall('first', 'claim', json.dumps({'value': assignee})),)),
                                    reply(content='done'))
            with RunTelemetry(store, 'run') as telemetry:
                execute_agent_fixture_job(ledger, 'run', manifest, job, '7' * 64, provider, telemetry=telemetry)
            run = values(store.samples('run'))
            self.assertEqual(run['requests_finished'], (2, 'observed'))
            self.assertEqual(run['accepted_output_tokens'], (8, 'observed'))
            self.assertEqual(run['verified_successes'], (1, 'observed'))
            self.assertEqual(run['gpu_hardware_samples'], (None, 'unavailable'))


if __name__ == '__main__':
    unittest.main()
