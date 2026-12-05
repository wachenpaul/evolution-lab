from pathlib import Path
from unittest.mock import patch
import tempfile
import unittest

from fastapi.testclient import TestClient

from evolution_lab.__main__ import main
from evolution_lab.api import create_app
from evolution_lab.archive import ActivityArchive
from evolution_lab.benchmarks import CaseRequest, Difficulty, Family, build_suite
from evolution_lab.control import ControlLedger
from evolution_lab.evaluation import Split
from evolution_lab.managed_runtime import ManagedFixtureRuntime
from evolution_lab.metrics import MetricStore
from evolution_lab.publishers import NvidiaSmi


ORIGIN = 'http://127.0.0.1:8765'
TOKEN = 'managed-fixture-test-local-only-token'
AUTH = {'Authorization': f'Bearer {TOKEN}'}


class ManagedRuntimeTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        directory = Path(work.name)
        self.ledger = ControlLedger(directory / 'control.db', clock=lambda: 100)
        self.archive = ActivityArchive(directory)
        self.suite = build_suite(CaseRequest(Family.INVOICE_CALCULATOR, Difficulty.L2, seed, Split.TRAIN)
                                 for seed in (7, 42, 105))
        self.runtime = ManagedFixtureRuntime(self.ledger, 'managed-run', self.suite,
                                             parallelism=1, archive=self.archive)
        self.client = TestClient(create_app(self.ledger, token=TOKEN, runtime=self.runtime, activity_archive=self.archive),
                                 base_url=ORIGIN)

    def command(self, name, revision=None, run_id='managed-run'):
        view = self.ledger.view(run_id)
        revision = view['revision'] if revision is None else revision
        return self.client.post(f'/api/v1/runs/{run_id}/commands', headers=AUTH,
                                json={'command_id': f'{name}-{revision}', 'action': name, 'expected_revision': revision,
                                      'reason': 'local test', 'confirmed': name == 'stop'})

    def test_api_start_pause_and_verified_resume_drive_actual_managed_fixtures(self):
        self.runtime.tick()
        self.assertEqual(self.ledger.jobs('managed-run'), [])
        self.assertEqual(self.command('start').json()['state'], 'RUNNING')
        self.runtime.tick()
        self.assertEqual(self.ledger.jobs('managed-run')[0]['status'], 'ACTIVE')
        self.assertEqual(self.command('pause').json()['state'], 'PAUSING')
        self.runtime.tick()
        self.assertEqual(self.ledger.view('managed-run')['state'], 'PAUSED')
        paused_revision = self.ledger.view('managed-run')['revision']
        self.assertEqual(self.command('resume', paused_revision - 1).status_code, 409)
        receipt = self.command('resume', paused_revision)
        self.assertEqual(receipt.json()['state'], 'RUNNING')
        self.runtime.tick()
        self.assertEqual(self.command('resume', paused_revision).json(), receipt.json())
        for _ in range(6):
            self.runtime.tick()
        self.assertEqual(self.ledger.view('managed-run')['state'], 'COMPLETED')
        self.assertEqual([job['status'] for job in self.ledger.jobs('managed-run')],
                         ['CANCELLED', 'COMPLETED', 'COMPLETED'])
        self.assertEqual(len(self.archive.artifacts('managed-run')), 1)

    def test_completed_run_publishes_verdicts_and_reservation_through_the_metrics_api(self):
        store = MetricStore(Path(self.ledger.path).parent / 'metrics.db')
        runtime = ManagedFixtureRuntime(self.ledger, 'metric-run', self.suite, parallelism=1, archive=self.archive,
                                        metrics=store, gpu=NvidiaSmi('evolution-lab-missing-nvidia-smi'))
        client = TestClient(create_app(self.ledger, token=TOKEN, runtime=runtime, activity_archive=self.archive,
                                       metrics_store=store), base_url=ORIGIN)
        self.runtime, self.client = runtime, client
        self.assertEqual(self.command('start', run_id='metric-run').json()['state'], 'RUNNING')
        for _ in range(8):
            runtime.tick()
        self.assertEqual(self.ledger.view('metric-run')['state'], 'COMPLETED')
        items = client.get('/api/v1/runs/metric-run/metrics', headers=AUTH).json()['items']
        metrics = {item['metric']: (item['value'], item['quality']) for item in items}
        self.assertEqual(metrics['verified_successes'], (3, 'observed'))
        self.assertEqual(metrics['gpu_seconds'][1], 'observed')
        self.assertEqual(metrics['gpu_utilization_mean_percent'], (None, 'unavailable'))
        kinds = [event.kind.value for event in self.archive.replay('metric-run')]
        self.assertEqual((kinds[0], kinds[-1]), ('run_started', 'run_stopped'))

    def test_runtime_cannot_authorize_an_unrelated_ready_run(self):
        self.ledger.create('other', manifest={'mode': 'synthetic-fixtures'}, token_limit=1,
                           step_limit=1, max_jobs=1, wall_seconds=10)
        self.ledger.preflight('other', expected_revision=0, report_ref='mismatched-proof', passed=True)
        self.assertEqual(self.command('start', run_id='other').status_code, 403)
        self.assertEqual(self.ledger.jobs('other'), [])

    def test_context_shutdown_closes_admission_and_reaps_sessions(self):
        running = self.command('start')
        self.assertEqual(running.status_code, 200)
        with self.runtime.running():
            pass
        self.assertEqual(self.ledger.view('managed-run')['state'], 'STOPPED')
        self.assertEqual(self.ledger.view('managed-run')['active_or_unknown_jobs'], 0)

    def test_operator_entry_prepares_managed_run_without_starting_it(self):
        separate = Path(self.ledger.path).parent / 'service.db'
        with patch.dict('os.environ', {'EVOLUTION_LAB_CONTROL_TOKEN': TOKEN}), patch('uvicorn.run') as server:
            code = main(['serve', '--db', str(separate), '--reference-run', 'prepared', '--confirm-fixtures'])
        self.assertEqual(code, 0)
        server.assert_called_once()
        self.assertEqual(server.call_args.kwargs['host'], '127.0.0.1')
        ledger = ControlLedger(separate)
        self.assertEqual(ledger.view('prepared')['state'], 'READY')
        self.assertEqual(ledger.jobs('prepared'), [])


if __name__ == '__main__':
    unittest.main()
