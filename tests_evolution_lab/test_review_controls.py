from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from evolution_lab.api import create_app
from evolution_lab.control import ControlLedger
from evolution_lab.curriculum import BenchmarkDraft, FactoryValidation
from evolution_lab.evaluation import Check, PublicTask, Split, TrustedCase, verify
from evolution_lab.evidence import AssessmentPlan, ComparisonPolicy, Screen, Trial, TrialKey, compare_assessment
from evolution_lab.factory_store import FactoryStore
from evolution_lab.mutation_reviews import MutationReviewStore
from evolution_lab.run_manifest import AdmissionBudget, RunManifest


ORIGIN = 'http://127.0.0.1:8765'
TOKEN = 'local-research-review-test-operator-token'
AUTH = {'Authorization': f'Bearer {TOKEN}'}


class ReviewControlTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        directory = Path(work.name)
        self.ledger = ControlLedger(directory / 'control.db')
        self.factory = FactoryStore(directory / 'factory.db')
        self.reviews = MutationReviewStore(directory / 'reviews.db')
        self.client = TestClient(create_app(self.ledger, token=TOKEN, factory_store=self.factory,
                                           review_store=self.reviews), base_url=ORIGIN)

    def test_factory_decision_requires_matching_independent_report_and_operator(self):
        draft = BenchmarkDraft('test-family', 1, 'draft-author', '1' * 64)
        self.factory.submit(draft, expected_revision=0)
        path = f'/api/v1/factory/{draft.sha256}'
        body = {'approved': True, 'expected_revision': 1, 'report_sha256': '4' * 64, 'command_id': 'review-a'}
        self.assertEqual(self.client.post(path + '/decision', json=body).status_code, 401)
        self.assertEqual(self.client.post(path + '/decision', headers=AUTH, json=body).status_code, 409)
        self.factory.record_validation(FactoryValidation(draft.sha256, 'independent-validator', '2' * 64,
                                                        '3' * 64, '4' * 64, True, 2, 2, True),
                                       expected_revision=1)
        detail = self.client.get(path, headers=AUTH)
        self.assertEqual(detail.json()['revision'], 2)
        self.assertTrue(detail.json()['editable'])
        self.assertNotIn('independent-validator', detail.text)
        body['expected_revision'] = 2
        denied = self.client.post(path + '/decision', headers={**AUTH, 'Origin': 'http://untrusted.invalid'}, json=body)
        self.assertEqual(denied.status_code, 403)
        receipt = self.client.post(path + '/decision', headers=AUTH, json=body)
        self.assertEqual(receipt.json()['state'], 'approved')
        self.assertEqual(self.client.post(path + '/decision', headers=AUTH, json=body).json(), receipt.json())

    def test_mutation_decision_is_scoped_to_its_candidate_and_requires_a_verified_gain(self):
        parent = RunManifest('1' * 40, '1' * 64, '2' * 64, '3' * 64, '4' * 64,
                             '5' * 64, '6' * 64, 42, AdmissionBudget(20, 5, 1, 10))
        child = replace(parent, candidate_sha256='7' * 64)
        self.ledger.create('candidate', manifest=child, token_limit=20, step_limit=5, max_jobs=1, wall_seconds=10)
        self.ledger.create('parent', manifest=parent, token_limit=20, step_limit=5, max_jobs=1, wall_seconds=10)
        policy = ComparisonPolicy(minimum_tasks=3, bootstrap_samples=200)

        def report(split):
            keys = tuple(TrialKey(f'{split.value}-{index}', 'fixture', '8' * 64, index, 0) for index in range(3))
            plan = AssessmentPlan(parent, child, split, keys, policy)
            trials = []
            for key in keys:
                case = TrustedCase(key.case_id, split, PublicTask('Set the synthetic flag.'), (Check('flag', 'value', True),))
                for candidate, after in ((parent, False), (child, True)):
                    trials.append(Trial(key, candidate, after, evaluation=verify(case, observed_state={'value': after})))
            return compare_assessment(plan, trials, Screen(True, True))

        train = report(Split.TRAIN)
        receipt = self.reviews.submit_training(train)
        path = f'/api/v1/runs/candidate/evolution/{receipt.id}'
        body = {'approve': True, 'expected_revision': 0, 'reason': 'Independent review complete'}
        self.assertFalse(self.client.get(path, headers=AUTH).json()['can_approve'])
        self.assertEqual(self.client.post(path + '/decision', headers=AUTH, json=body).status_code, 409)
        self.reviews.seal_holdout(train, report(Split.LOCKED_HOLDOUT), expected_revision=0)
        self.assertEqual(self.client.get(path.replace('/candidate/', '/parent/'), headers=AUTH).status_code, 404)
        detail = self.client.get(path, headers=AUTH)
        self.assertTrue(detail.json()['can_approve'])
        self.assertNotIn('locked_holdout-', detail.text)
        body['expected_revision'] = 1
        response = self.client.post(path + '/decision', headers=AUTH, json=body)
        self.assertEqual(response.json()['state'], 'approved')
        self.assertFalse(response.json()['editable'])


if __name__ == '__main__':
    unittest.main()
