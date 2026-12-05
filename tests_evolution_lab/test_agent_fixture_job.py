import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from evolution_lab.agent_fixture_job import AgentFixtureJob, execute_agent_fixture_job
from evolution_lab.archive import ActivityArchive, ActivityKind
from evolution_lab.benchmarks import CaseRequest, Difficulty, Family, generate_case
from evolution_lab.control import ControlLedger
from evolution_lab.evaluation import Split, Verdict
from evolution_lab.fixture_agent import AgentBudget, AgentOutcome
from evolution_lab.local_provider import InferenceResult, ProviderStatus
from evolution_lab.provider_protocol import ToolCall
from evolution_lab.run_manifest import AdmissionBudget, RunManifest
from test_fixture_agent import FixtureModel, MODEL, reply


class AgentFixtureJobTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.ledger = ControlLedger(root / 'control.db')
        self.archive = ActivityArchive(root)
        self.case = generate_case(CaseRequest(Family.ISSUE_TRIAGE, Difficulty.L1, 7, Split.TRAIN))
        self.job = AgentFixtureJob('agent-fixture', self.case, MODEL, AgentBudget(3, 2, 100, 8, 2))
        self.manifest = RunManifest('1' * 40, '2' * 64, '3' * 64, '4' * 64, self.job.sha256, '5' * 64,
                                    '6' * 64, 7, AdmissionBudget(100, 5, 1, 4))
        self.approval = '7' * 64

    def prepare(self):
        view = self.ledger.create('run', manifest=self.manifest, token_limit=100, step_limit=5, max_jobs=1, wall_seconds=4)
        view = self.ledger.preflight('run', expected_revision=view['revision'], report_ref=self.approval, passed=True)
        self.ledger.command('run', command_id='start', actor='reviewer', action='start', expected_revision=view['revision'],
                            reason='Approved synthetic fixture')

    def run_job(self, provider, approval=None):
        return execute_agent_fixture_job(self.ledger, 'run', self.manifest, self.job, self.approval if approval is None else approval,
                                         provider, archive=self.archive)

    def test_receipt_requires_existing_approval_and_records_independent_outcome(self):
        self.prepare()
        assignee = dict(self.case.public_task.inputs)['assignee']
        provider = FixtureModel(reply(calls=(ToolCall('first', 'claim', json.dumps({'value': assignee})),)),
                                reply(content='unpublished model text'))
        with self.assertRaises(ValueError):
            self.run_job(provider, approval='8' * 64)
        self.assertEqual(provider.requests, [])
        result = self.run_job(provider)
        self.assertEqual((result.outcome, result.evaluation.verdict), (AgentOutcome.EVALUATED, Verdict.PASS))
        run = self.ledger.view('run')
        self.assertEqual((run['active_or_unknown_jobs'], run['tokens_used'], run['steps_used']), (0, 20, 3))
        events = self.archive.replay('run')
        self.assertEqual([event.kind for event in events], [
            ActivityKind.JOB_STARTED, ActivityKind.TURN_FINISHED, ActivityKind.TOOL_RESULT, ActivityKind.TURN_FINISHED,
            ActivityKind.JOB_FINISHED])
        self.assertEqual([(event.turn_id, event.step) for event in events[1:4]],
                         [('turn-1', None), ('turn-1', 1), ('turn-2', None)])
        bodies = b''.join(self.archive.read_blob(item.blob) for item in self.archive.trusted_replay('run') if item.blob)
        self.assertNotIn(b'unpublished model text', bodies)
        self.assertNotIn(assignee.encode(), bodies)
        self.assertEqual(self.archive.replay_training('run'), ())

    def test_disconnect_leaves_active_reservation_uncertain(self):
        self.prepare()
        result = self.run_job(FixtureModel(InferenceResult(ProviderStatus.CONNECTION_ERROR, 1)))
        self.assertEqual(result.outcome, AgentOutcome.PROVIDER_FAILURE)
        self.assertEqual(self.ledger.view('run')['state'], 'RECOVERY_REQUIRED')
        self.assertEqual(self.ledger.view('run')['tokens_reserved'], 100)
        self.assertEqual([event.kind for event in self.archive.replay('run')],
                         [ActivityKind.JOB_STARTED, ActivityKind.TURN_FINISHED])

    def test_cancel_between_request_and_terminal_reply_discards_evaluation(self):
        self.prepare()

        class StopDuringReply(FixtureModel):
            def complete(inner_self, request, *, deadline, cancellation):
                revision = self.ledger.view('run')['revision']
                self.ledger.command('run', command_id='stop', actor='reviewer', action='stop', expected_revision=revision,
                                    confirmed=True, reason='Stop bounded synthetic run')
                return super().complete(request, deadline=deadline, cancellation=cancellation)

        result = self.run_job(StopDuringReply(reply()))
        self.assertEqual(result.outcome, AgentOutcome.CANCELLED)
        self.assertIsNone(result.evaluation)
        self.assertEqual(self.ledger.jobs('run')[0]['status'], 'CANCELLED')
        self.assertEqual(self.archive.replay_training('run'), ())


if __name__ == '__main__':
    unittest.main()
