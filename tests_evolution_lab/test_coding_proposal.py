import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from evolution_lab.benchmarks import Family
from evolution_lab.coding_proposal import ProposalOutcome, ProposalPlan, propose_coding_source
from evolution_lab.control import ControlLedger
from evolution_lab.local_provider import InferenceResult, ProviderStatus
from evolution_lab.provider_protocol import ChatResponse, FinishReason, TokenUsage, ToolCall
from evolution_lab.run_manifest import AdmissionBudget, RunManifest


class ProposalTests(unittest.TestCase):
    def setUp(self):
        storage = TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name)
        self.ledger = ControlLedger(self.root / 'ledger.db')
        self.plan = ProposalPlan(Family.INVOICE_CALCULATOR, 'test-model', 42, 500, 300)
        self.manifest = RunManifest('1' * 40, '1' * 64, '2' * 64, '3' * 64, self.plan.sha256, '4' * 64,
                                    '5' * 64, self.plan.seed, AdmissionBudget(500, 1, 1, 900))
        view = self.ledger.create('run', manifest=self.manifest, token_limit=500, step_limit=1, max_jobs=1, wall_seconds=900)
        self.approval_sha = '6' * 64
        view = self.ledger.preflight('run', expected_revision=view['revision'], report_ref=self.approval_sha, passed=True)
        self.ledger.command('run', action='start', command_id='start', actor='reviewer',
                            reason='Approved synthetic model fixture', expected_revision=view['revision'])

    def test_plan_allows_long_thinking_answers(self):
        plan = ProposalPlan(Family.INVOICE_CALCULATOR, 'test-model', 42, 65_536, 16_384)
        self.assertEqual(plan.specification()['completion_limit'], 16_384)
        self.assertEqual(plan.specification()['job_wall_seconds'], 600)
        with self.assertRaises(ValueError):
            ProposalPlan(Family.INVOICE_CALCULATOR, 'test-model', 42, 1_000, 1_001)

    def propose(self, response):
        requests = []

        class FakeProvider:
            def complete(self_, request, *, deadline, cancellation):
                requests.append(request)
                return response

        run = propose_coding_source(self.ledger, 'run', self.manifest, self.plan, self.approval_sha, FakeProvider())
        self.assertEqual(len(requests), 1)
        return run, requests[0]

    def response(self, code, usage=TokenUsage(200, 200, 400)):
        call = ToolCall('submit-1', 'submit_source', json.dumps({'source': code}))
        return InferenceResult(ProviderStatus.COMPLETED, 1, ChatResponse('', '', '', (call,), FinishReason.TOOL_CALLS,
                                                                      usage, self.plan.model, 'response-1'))

    def test_quarantines_proposal_bytes_without_executing_them(self):
        code = 'raise RuntimeError("imported on supervisor")\n\ndef invoice(example):\n    return 0\n'
        result, request = self.propose(self.response(code))
        self.assertEqual(result.outcome, ProposalOutcome.QUARANTINED)
        self.assertEqual([tool.name for tool in request.tools], ['submit_source'])
        self.assertNotIn('Examples:', repr(request))
        self.assertNotIn('imported on supervisor', repr(result))
        destination = self.root / 'review.py'
        result.write_private_source(destination)
        self.assertEqual(destination.read_text(), code)
        with self.assertRaises(FileExistsError):
            result.write_private_source(destination)
        self.assertEqual(self.ledger.jobs('run')[0]['tokens_used'], 400)

    def test_large_source_has_no_size_cap(self):
        code = 'def invoice(example):\n    return 0\n' + '# padding\n' * 20_000
        self.assertGreater(len(code), 65_536)
        result, _ = self.propose(self.response(code))
        self.assertEqual(result.outcome, ProposalOutcome.QUARANTINED)

    def test_invalid_module_is_never_exportable(self):
        result, _ = self.propose(self.response('def tags(values):\n   return []\n'))
        self.assertEqual(result.outcome, ProposalOutcome.REJECTED)
        with self.assertRaises(ValueError):
            result.write_private_source(self.root / 'invalid.py')

    def test_ambiguous_transport_preserves_reservation(self):
        result, _ = self.propose(InferenceResult(ProviderStatus.CONNECTION_ERROR, 1))
        self.assertEqual(result.outcome, ProposalOutcome.RECOVERY_REQUIRED)
        self.assertEqual(self.ledger.jobs('run')[0]['status'], 'UNKNOWN')
        self.assertEqual(self.ledger.view('run')['state'], 'RECOVERY_REQUIRED')

    def test_reported_budget_overrun_rejects_source(self):
        result, _ = self.propose(self.response('def invoice(example):\n    return 0\n', TokenUsage(450, 200, 650)))
        self.assertEqual(result.outcome, ProposalOutcome.REJECTED)
        self.assertEqual(self.ledger.jobs('run')[0]['tokens_used'], 650)


if __name__ == '__main__':
    unittest.main()
