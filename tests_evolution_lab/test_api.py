import json
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from evolution_lab.api import PreflightDecision, create_app
from evolution_lab.archive import ActivityArchive, ActivityDraft, ActivityKind
from evolution_lab.control import ControlLedger
from evolution_lab.curriculum import BenchmarkDraft
from evolution_lab.evaluation import Split
from evolution_lab.evidence import AssessmentPlan, ComparisonPolicy, Screen, TrialKey, compare_assessment
from evolution_lab.factory_store import FactoryStore
from evolution_lab.metrics import MetricStore, MetricWindow
from evolution_lab.mutation_reviews import MutationReviewStore
from evolution_lab.run_manifest import AdmissionBudget, RunManifest


TOKEN = 'local-test-token-with-sufficient-length'
AUTH = {'Authorization': f'Bearer {TOKEN}'}
ORIGIN = 'http://127.0.0.1:8765'


class FixtureRuntime:
    def preflight(self, run):
        return PreflightDecision('private-preflight-ref', True)

    def authorize(self, action, run):
        return run['id'] == 'run-a'


class APITests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.ledger = ControlLedger(Path(directory.name) / 'control.db', clock=lambda: 10)
        self.client = TestClient(create_app(self.ledger, token=TOKEN, runtime=FixtureRuntime()),
                                 base_url=ORIGIN)

    def create(self, run_id='run-a'):
        return self.ledger.create(run_id, manifest={'private': 'private-marker'},
                                  token_limit=20, step_limit=5, max_jobs=2, wall_seconds=10)

    def command(self, action, revision, command_id=None, **extra):
        payload = {'command_id': command_id or f'{action}-{revision}', 'action': action,
                   'expected_revision': revision, 'reason': 'private-operator-reason', **extra}
        return self.client.post('/api/v1/runs/run-a/commands', json=payload, headers=AUTH)

    def ready(self):
        self.create()
        response = self.client.post('/api/v1/runs/run-a/preflight', json={'expected_revision': 0}, headers=AUTH)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_authentication_origin_and_host(self):
        self.create()
        self.assertEqual(self.client.get('/api/v1/health').status_code, 200)
        self.assertEqual(self.client.get('/api/v1/runs').status_code, 401)
        self.assertEqual(self.client.get('/api/v1/runs', headers=AUTH).status_code, 200)
        self.assertEqual(self.client.get('/api/v1/health', headers={'Host': 'external.invalid'}).status_code, 400)
        case = {'expected_revision': 0}
        self.assertEqual(self.client.post('/api/v1/runs/run-a/preflight', json=case,
                                          headers={**AUTH, 'Origin': 'http://external.invalid'}).status_code, 403)
        response = self.client.post('/api/v1/runs/run-a/preflight', json=case,
                                    headers={**AUTH, 'Origin': ORIGIN})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('Access-Control-Allow-Origin', response.headers)

    def test_no_runtime_cannot_approve_preflight_or_start(self):
        self.create()
        client = TestClient(create_app(self.ledger, token=TOKEN), base_url=ORIGIN)
        response = client.post('/api/v1/runs/run-a/preflight', json={'expected_revision': 0}, headers=AUTH)
        self.assertEqual(response.status_code, 403)
        self.ledger.preflight('run-a', expected_revision=0, report_ref='earlier-preflight', passed=True)
        response = client.post('/api/v1/runs/run-a/commands', headers=AUTH, json={
            'command_id': 'start', 'action': 'start', 'reason': 'test', 'expected_revision': 1,
        })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.ledger.view('run-a')['state'], 'READY')

    def test_commands_require_revision_and_return_original_ack_on_replay(self):
        ready = self.ready()
        first = self.command('start', ready['revision'], command_id='my-start')
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()['state'], 'RUNNING')
        drained = self.command('drain', first.json()['revision'])
        self.assertEqual(drained.json()['state'], 'DRAINING')
        self.assertEqual(self.command('start', ready['revision'], command_id='my-start').json(), first.json())
        self.assertEqual(self.command('stop', first.json()['revision'], confirmed=True).status_code, 409)
        current = drained.json()['revision']
        self.assertEqual(self.command('stop', current).status_code, 409)
        stopped = self.command('stop', current, confirmed=True)
        self.assertEqual(stopped.json()['state'], 'STOPPING')
        self.assertFalse(stopped.json()['admission_open'])

    def test_redacted_replay_retains_sequence_and_resumes(self):
        ready = self.ready()
        started = self.command('start', ready['revision'])
        self.assertEqual(started.status_code, 200)
        self.ledger.reserve('run-a', 'fixture-job', tokens=1, steps=1, wall_seconds=1)
        response = self.client.get('/api/v1/runs/run-a/audit?limit=2', headers=AUTH)
        self.assertEqual(response.status_code, 200)
        cursor = response.json()['next_cursor']
        stream = self.client.get('/api/v1/runs/run-a/events', headers={**AUTH, 'Last-Event-ID': str(cursor)})
        self.assertEqual(stream.status_code, 200)
        self.assertTrue(stream.headers['content-type'].startswith('text/event-stream'))
        events = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith('data: ')]
        self.assertEqual([event['seq'] for event in events], [cursor + 1, cursor + 2])
        self.assertEqual([event['kind'] for event in events], ['command.applied', 'job.reserved'])
        for secret in ('private-preflight-ref', 'private-marker', 'private-operator-reason', TOKEN):
            self.assertNotIn(secret, response.text + stream.text + started.text)
        self.assertEqual(self.client.get('/api/v1/runs/run-a/events', headers={**AUTH, 'Last-Event-ID': '-1'}).status_code, 422)
        self.assertEqual(self.client.get('/api/v1/runs/run-a/jobs', headers=AUTH).json()['items'][0]['id'], 'fixture-job')

    def test_pagination_empty_metrics_and_errors(self):
        self.create('run-b')
        self.create('run-a')
        first = self.client.get('/api/v1/runs?limit=1', headers=AUTH).json()
        second = self.client.get('/api/v1/runs?limit=1&after=' + first['next_cursor'], headers=AUTH).json()
        self.assertEqual([first['items'][0]['id'], second['items'][0]['id']], ['run-a', 'run-b'])
        self.assertIsNone(second['next_cursor'])
        self.assertEqual(self.client.get('/api/v1/runs/run-a/metrics?window=5m', headers=AUTH).json()['items'], [])
        self.assertEqual(self.client.get('/api/v1/runs/missing/metrics', headers=AUTH).status_code, 404)
        self.assertEqual(self.client.get('/api/v1/runs/run-a/metrics?window=2d', headers=AUTH).status_code, 422)

    def test_invalid_body_is_bounded_and_not_echoed(self):
        self.create()
        path = '/api/v1/runs/run-a/preflight'
        response = self.client.post(path, headers=AUTH, json={'expected_revision': False, 'hidden': 'sensitive'})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn('sensitive', response.text)
        response = self.client.post(path, headers=AUTH, content=b'x' * 17000)
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.ledger.view('run-a')['state'], 'DRAFT')

    def test_create_validates_manifest_and_enforces_host_limits(self):
        body = {'id': 'operator-draft', 'manifest': {
            'schema_version': 1, 'upstream_commit': '1' * 40, 'candidate_sha256': '2' * 64,
            'model_checkpoint_sha256': '3' * 64, 'inference_profile_sha256': '4' * 64,
            'benchmark_suite_sha256': '5' * 64, 'environment_sha256': '6' * 64,
            'policy_sha256': '7' * 64, 'seed': 17,
            'budget': {'token_limit': 20, 'step_limit': 5, 'max_jobs': 2, 'wall_seconds': 10},
        }}
        response = self.client.post('/api/v1/runs', json=body, headers=AUTH)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['state'], 'DRAFT')
        self.assertEqual(self.client.post('/api/v1/runs', json=body, headers=AUTH).status_code, 409)
        body['id'] = 'over-cap'
        body['manifest']['budget']['max_jobs'] = 999
        self.assertEqual(self.client.post('/api/v1/runs', json=body, headers=AUTH).status_code, 422)

    def test_scheduler_concurrency_only_changes_future_admission(self):
        state = self.ready()
        state = self.command('start', state['revision']).json()
        self.ledger.reserve('run-a', 'already-admitted', tokens=1, steps=1, wall_seconds=1)
        route = '/api/v1/runs/run-a/scheduler'
        stale = self.client.patch(route, json={'expected_revision': state['revision'], 'slots': 1}, headers=AUTH)
        self.assertEqual(stale.status_code, 409)
        current = self.ledger.view('run-a')['revision']
        rejected = self.client.patch(route, json={'expected_revision': current, 'slots': 3}, headers=AUTH)
        self.assertEqual(rejected.status_code, 409)
        changed = self.client.patch(route, json={'expected_revision': current, 'slots': 1}, headers=AUTH)
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(changed.json()['scheduler_slots'], 1)
        self.assertEqual(changed.json()['max_jobs'], 2)
        self.assertFalse(changed.json()['admission_open'])
        self.assertEqual(changed.json()['active_or_unknown_jobs'], 1)
        events = self.client.get('/api/v1/runs/run-a/audit', headers=AUTH).json()['items']
        self.assertEqual(events[-1]['kind'], 'scheduler.changed')

    def test_receipt_replay_survives_runtime_unavailability(self):
        state = self.ready()
        first = self.command('start', state['revision'], command_id='start-once')
        self.assertEqual(first.status_code, 200)
        self.client = TestClient(create_app(self.ledger, token=TOKEN), base_url=ORIGIN)
        replay = self.command('start', state['revision'], command_id='start-once')
        self.assertEqual(replay.json(), first.json())
        self.assertEqual(self.command('start', state['revision'], command_id='different-command').status_code, 403)

    def test_activity_projection_excludes_holdout_payload_and_cursor_gaps(self):
        self.create()
        directory = Path(self.ledger.path).parent
        archive = ActivityArchive(directory)
        archive.append(ActivityDraft('run-a', ActivityKind.RUN_STARTED))
        archive.append(ActivityDraft('run-a', ActivityKind.JOB_FINISHED, 'sealed-job',
                                     split=Split.LOCKED_HOLDOUT), payload=b'sealed-observation')
        archive.append(ActivityDraft('run-a', ActivityKind.JOB_FINISHED, 'training-job',
                                     split=Split.TRAIN), payload=b'raw-training-observation')
        client = TestClient(create_app(self.ledger, token=TOKEN, activity_archive=archive), base_url=ORIGIN)
        route = '/api/v1/runs/run-a/activity?limit=1'
        first = client.get(route, headers=AUTH).json()
        self.assertEqual(first['next_cursor'], 1)
        later = client.get(route + '&after=1', headers=AUTH)
        self.assertEqual([row['cursor'] for row in later.json()['items']], [2])
        self.assertIsNone(later.json()['next_cursor'])
        for value in ('sealed', 'raw-training-observation', 'blob', 'sha256'):
            self.assertNotIn(value, later.text)
        summary = '/api/v1/runs/run-a/observer'
        self.assertEqual(client.get(summary, headers=AUTH).json()['status'], 'unavailable')
        archive.approve_training('run-a', 'training-job')
        projected = client.get(summary, headers=AUTH)
        self.assertEqual(projected.json()['status'], 'complete')
        self.assertEqual(projected.json()['sources'][0]['job_id'], 'training-job')
        self.assertNotIn('sealed-job', projected.text)
        self.assertNotIn('raw-training-observation', projected.text)

    def test_metric_route_returns_explicitly_unavailable_samples(self):
        self.create()
        directory = Path(self.ledger.path).parent
        store = MetricStore(directory / 'metrics.db')
        store.record_window(MetricWindow('run-a', 'run', 0, 10, 100))
        client = TestClient(create_app(self.ledger, token=TOKEN, metrics_store=store), base_url=ORIGIN)
        samples = client.get('/api/v1/runs/run-a/metrics', headers=AUTH).json()['items']
        self.assertTrue(samples)
        by_name = {item['metric']: item for item in samples}
        self.assertEqual(by_name.pop('window_seconds')['value'], 10.0)
        for item in by_name.values():
            self.assertIsNone(item['value'])
            self.assertEqual(item['quality'], 'unavailable')

    def test_operator_research_queries_project_only_scoped_review_metadata(self):
        directory = Path(self.ledger.path).parent
        store = FactoryStore(directory / 'factory.db')
        draft = BenchmarkDraft('synthetic-triage', 1, 'trusted-author-marker', '1' * 64)
        store.submit(draft, expected_revision=0)

        mutation = MutationReviewStore(directory / 'review.db')
        parent = RunManifest('1' * 40, '1' * 64, '2' * 64, '3' * 64, '4' * 64,
                             '5' * 64, '6' * 64, 42, AdmissionBudget(20, 5, 1, 10))
        child = replace(parent, candidate_sha256='7' * 64)
        plan = AssessmentPlan(parent, child, Split.TRAIN,
                              (TrialKey('private-fixture', 'fixture', '8' * 64, None, 0),), ComparisonPolicy())
        receipt = mutation.submit_training(compare_assessment(plan, (), Screen(True, True)))
        self.ledger.create('candidate', manifest=child, token_limit=20, step_limit=5, max_jobs=1, wall_seconds=10)
        self.ledger.create('parent', manifest=parent, token_limit=20, step_limit=5, max_jobs=1, wall_seconds=10)

        options = dict(factory_store=store, review_store=mutation)
        client = TestClient(create_app(self.ledger, token=TOKEN, **options), base_url=ORIGIN)
        factory = client.get('/api/v1/factory', headers=AUTH)
        self.assertEqual(factory.json()['items'][0]['status'], 'quarantined')
        self.assertNotIn('trusted-author-marker', factory.text)
        result = client.get('/api/v1/runs/candidate/evolution', headers=AUTH)
        self.assertEqual(result.json()['items'][0]['id'], receipt.id)
        self.assertNotIn('private-fixture', result.text)
        self.assertEqual(client.get('/api/v1/runs/parent/evolution', headers=AUTH).json()['items'], [])
        readonly = TestClient(create_app(self.ledger, **options), base_url=ORIGIN)
        self.assertEqual(readonly.get('/api/v1/factory').status_code, 403)
        self.assertEqual(readonly.get('/api/v1/runs/candidate/evolution').status_code, 403)


if __name__ == '__main__':
    unittest.main()
