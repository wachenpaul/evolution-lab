from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from evolution_lab.evaluation import Check, PublicTask, Split, TrustedCase, verify
from evolution_lab.evidence import AssessmentPlan, ComparisonPolicy, EvidenceOutcome, Screen, Trial, TrialKey, compare_assessment
from evolution_lab.mutation_reviews import MutationReviewStore, ReviewError, ReviewState
from evolution_lab.run_manifest import AdmissionBudget, RunManifest


class MutationReviewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'reviews.sqlite'
        self.store = MutationReviewStore(self.path)
        self.parent = RunManifest('1' * 40, '1' * 64, '2' * 64, '3' * 64, '4' * 64,
                                  '5' * 64, '6' * 64, 42, AdmissionBudget(1000, 100, 2, 60))
        self.child = replace(self.parent, candidate_sha256='7' * 64)

    def report(self, split, *, gain=True, child=None):
        keys = tuple(TrialKey(f'{split.value}-marker-{index}', 'fixture', '8' * 64, index, 0)
                     for index in range(3))
        plan = AssessmentPlan(self.parent, child or self.child, split, keys,
                              ComparisonPolicy(minimum_tasks=3, bootstrap_samples=200))
        trials = []
        for key in keys:
            case = TrustedCase(key.case_id, split, PublicTask('Set the synthetic flag.'), (Check('flag', 'value', True),))
            for manifest, is_child in ((plan.parent, False), (plan.child, True)):
                independent = verify(case, observed_state={'value': is_child == gain})
                trials.append(Trial(key, manifest, is_child, evaluation=independent))
        return compare_assessment(plan, trials, Screen(True, True))

    def test_requires_independent_holdout_before_any_approval(self):
        submitted = self.store.submit_training(self.report(Split.TRAIN))
        with self.assertRaisesRegex(ReviewError, 'verified gain'):
            self.store.decide(submitted.id, expected_revision=0, approve=True, reviewer='operator', reason='tested')
        self.assertEqual(self.store.operator_review(submitted.id).state, ReviewState.TRAIN_RECORDED)

    def test_reopened_store_preserves_approval_and_holdout_blind_training(self):
        train = self.report(Split.TRAIN)
        submitted = self.store.submit_training(train)
        before = self.store.training_evidence(submitted.id)
        sealed = self.store.seal_holdout(train, self.report(Split.LOCKED_HOLDOUT), expected_revision=0)
        self.assertEqual(sealed.outcome, EvidenceOutcome.VERIFIED_GAIN)
        self.assertEqual(sealed.state, ReviewState.HOLDOUT_RECORDED)
        restarted = MutationReviewStore(self.path)
        approved = restarted.decide(submitted.id, expected_revision=1, approve=True, reviewer='operator', reason='reviewed')
        self.assertEqual(approved.state, ReviewState.APPROVED)
        self.assertEqual(MutationReviewStore(self.path).operator_review(submitted.id), approved)
        self.assertEqual(restarted.submit_training(train), submitted)
        self.assertEqual(restarted.training_evidence(submitted.id), before)
        self.assertNotIn(b'locked_holdout', before)
        self.assertNotIn(b'verified_gain', before)
        self.assertNotIn(b'operator', before)

    def test_regression_is_retained_and_cannot_be_approved(self):
        train = self.report(Split.TRAIN)
        submitted = self.store.submit_training(train)
        sealed = self.store.seal_holdout(train, self.report(Split.LOCKED_HOLDOUT, gain=False), expected_revision=0)
        self.assertEqual(sealed.outcome, EvidenceOutcome.REGRESSION)
        with self.assertRaisesRegex(ReviewError, 'verified gain'):
            self.store.decide(submitted.id, expected_revision=1, approve=True, reviewer='operator', reason='tested')
        declined = self.store.decide(submitted.id, expected_revision=1, approve=False, reviewer='operator', reason='regression')
        self.assertEqual(declined.state, ReviewState.DECLINED)

    def test_stale_review_and_conflicting_verifier_condition_leave_store_unchanged(self):
        train = self.report(Split.TRAIN)
        self.assertEqual(self.store.submit_training(train), self.store.submit_training(train))
        other = self.report(Split.LOCKED_HOLDOUT, child=replace(self.child, candidate_sha256='9' * 64))
        with self.assertRaises(ReviewError):
            self.store.seal_holdout(train, other, expected_revision=0)
        sealed = self.store.seal_holdout(train, self.report(Split.LOCKED_HOLDOUT), expected_revision=0)
        with self.assertRaisesRegex(ReviewError, 'revision'):
            self.store.decide(sealed.id, expected_revision=0, approve=True, reviewer='operator', reason='tested')
        self.assertEqual(self.store.operator_review(sealed.id), sealed)


if __name__ == '__main__':
    unittest.main()
