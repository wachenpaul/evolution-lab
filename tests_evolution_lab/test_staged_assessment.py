from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from evolution_lab.evaluation import Check, PublicTask, Split, TrustedCase, verify
from evolution_lab.evidence import AssessmentPlan, ComparisonPolicy, EvidenceOutcome, Trial, TrialKey
from evolution_lab.mutation_reviews import MutationReviewStore, ReviewState
from evolution_lab.run_manifest import AdmissionBudget, RunManifest
from evolution_lab.staged_assessment import AssessmentStage, AssessmentStatus, StagedAssessment, StagedProtocol


class StageTests(unittest.TestCase):
    def setUp(self):
        self.parent = RunManifest('1' * 40, '1' * 64, '2' * 64, '3' * 64, '4' * 64,
                                  '5' * 64, '6' * 64, 42, AdmissionBudget(1000, 100, 2, 60))
        child = replace(self.parent, candidate_sha256='7' * 64)
        self.policy = ComparisonPolicy(minimum_tasks=3, bootstrap_samples=200)
        self.protocol = StagedProtocol(
            self.plan('regression', child), self.plan('fresh', child), self.plan('fresh', child, repetition=1),
            self.plan('private', child, split=Split.LOCKED_HOLDOUT),
        )

    def plan(self, prefix, child, *, split=Split.TRAIN, repetition=0):
        keys = tuple(TrialKey(f'{prefix}-{i}', 'fixture', '8' * 64, i, repetition) for i in range(3))
        return AssessmentPlan(self.parent, child, split, keys, self.policy)

    def trials(self, plan, parent, child):
        cases = tuple(TrustedCase(key.case_id, plan.split, PublicTask('Set the synthetic flag.'),
                                  (Check('flag', 'is_set', True),)) for key in plan.keys)
        return tuple(Trial(key, manifest, is_child,
                           evaluation=verify(case, observed_state={'is_set': value}))
                     for key, case in zip(plan.keys, cases)
                     for manifest, is_child, value in ((plan.parent, False, parent), (plan.child, True, child)))

    def screen(self, stage):
        stage.record_screen(AssessmentStage.INTEGRITY, evidence_sha256='a' * 64, passed=True)
        stage.record_screen(AssessmentStage.SMOKE, evidence_sha256='b' * 64, passed=True)

    def test_records_ordered_checks_and_keeps_holdout_out_of_training_view(self):
        assessment = StagedAssessment(self.protocol)
        with self.assertRaises(ValueError):
            assessment.record_trials(AssessmentStage.HOLDOUT, ())
        self.screen(assessment)
        for stage, plan, parent in [
            (AssessmentStage.REGRESSION, self.protocol.regression, True),
            (AssessmentStage.FRESH_TRAIN, self.protocol.fresh, False),
            (AssessmentStage.REPEAT_TRAIN, self.protocol.repetition, False),
        ]:
            assessment.record_trials(stage, self.trials(plan, parent, True))
        self.assertEqual(assessment.stage, AssessmentStage.HOLDOUT)
        train = assessment.training_reports()
        assessment.record_trials(AssessmentStage.HOLDOUT, self.trials(self.protocol.holdout, False, True))
        self.assertEqual(assessment.status, AssessmentStatus.REVIEW_READY)
        self.assertEqual(assessment.training_reports(), train)
        self.assertNotIn('private-', str(train))
        self.assertEqual(assessment.operator_review().outcome, EvidenceOutcome.VERIFIED_GAIN)
        with tempfile.TemporaryDirectory() as work:
            store = MutationReviewStore(Path(work) / 'review.db')
            receipt = assessment.persist_evidence(store)
            self.assertEqual(receipt.state, ReviewState.HOLDOUT_RECORDED)
            self.assertEqual(assessment.persist_evidence(store), receipt)

    def test_noop_failed_smoke_and_regression_never_progress_to_holdout(self):
        unchanged = StagedProtocol(
            self.plan('regression', self.parent), self.plan('fresh', self.parent),
            self.plan('fresh', self.parent, repetition=1),
            self.plan('private', self.parent, split=Split.LOCKED_HOLDOUT),
        )
        self.assertEqual(StagedAssessment(unchanged).status, AssessmentStatus.NO_OP)
        stage = StagedAssessment(self.protocol)
        stage.record_screen(AssessmentStage.INTEGRITY, evidence_sha256='a' * 64, passed=True)
        stage.record_screen(AssessmentStage.SMOKE, evidence_sha256='b' * 64, passed=False)
        self.assertEqual(stage.status, AssessmentStatus.REJECTED)
        self.assertIsNone(stage.stage)
        stage = StagedAssessment(self.protocol)
        self.screen(stage)
        stage.record_trials(AssessmentStage.REGRESSION, self.trials(self.protocol.regression, True, False))
        self.assertEqual(stage.status, AssessmentStatus.REJECTED)
        with self.assertRaises(ValueError):
            stage.operator_review()

    def test_incomplete_pairs_and_nonrepeating_improvement_are_inconclusive(self):
        assessment = StagedAssessment(self.protocol)
        self.screen(assessment)
        assessment.record_trials(AssessmentStage.REGRESSION, self.trials(self.protocol.regression, True, True)[:-1])
        self.assertEqual(assessment.status, AssessmentStatus.INCONCLUSIVE)
        assessment = StagedAssessment(self.protocol)
        self.screen(assessment)
        assessment.record_trials(AssessmentStage.REGRESSION, self.trials(self.protocol.regression, True, True))
        assessment.record_trials(AssessmentStage.FRESH_TRAIN, self.trials(self.protocol.fresh, False, True))
        assessment.record_trials(AssessmentStage.REPEAT_TRAIN, self.trials(self.protocol.repetition, True, True))
        self.assertEqual(assessment.status, AssessmentStatus.INCONCLUSIVE)

    def test_protocol_rejects_case_overlap_changed_conditions_and_unplanned_repetition(self):
        for changes in (
            {'holdout': replace(self.protocol.holdout, keys=self.protocol.fresh.keys)},
            {'holdout': replace(self.protocol.holdout, policy=replace(self.policy, resampling_seed=3))},
            {'repetition': self.protocol.fresh},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.protocol, **changes)


if __name__ == '__main__':
    unittest.main()
