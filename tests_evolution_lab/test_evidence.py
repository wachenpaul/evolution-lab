import unittest
from dataclasses import replace

from evolution_lab.evaluation import Check, Evaluation, PublicTask, Split, TrustedCase, Verdict, verify
from evolution_lab.evidence import (
    AssessmentPlan,
    ComparisonPolicy,
    EvidenceOutcome,
    Failure,
    MutationState,
    ResourceCost,
    Screen,
    Trial,
    TrialKey,
    compare_assessment,
    describe_changes,
    review_mutation,
)
from evolution_lab.run_manifest import AdmissionBudget, RunManifest
from evolution_lab.snapshot import identify


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.parent = RunManifest('1' * 40, '1' * 64, '2' * 64, '3' * 64, '4' * 64,
                                  '5' * 64, '6' * 64, 42, AdmissionBudget(1000, 100, 2, 60))
        self.child = replace(self.parent, candidate_sha256='7' * 64)
        self.policy = ComparisonPolicy(minimum_tasks=3, minimum_effect=0.1, bootstrap_samples=200)
        self.screen = Screen(integrity_passed=True, smoke_passed=True)

    def plan(self, split=Split.TRAIN, *, parent=None, child=None, task_count=4, repeats=1):
        keys = tuple(TrialKey(f'{split.value}-{i}', 'coding' if i < 2 else 'browser', '8' * 64, i, r)
                     for i in range(task_count) for r in range(repeats))
        return AssessmentPlan(parent or self.parent, child or self.child, split, keys, self.policy)

    def trial(self, plan, key, *, child, passed, cost=None):
        case = TrustedCase(key.case_id, plan.split, PublicTask('Set the synthetic fixture flag.'),
                           (Check('flag set', 'flag', True),))
        capture = verify(case, observed_state={'flag': passed})
        return Trial(key, plan.child if child else plan.parent, child, evaluation=capture, cost=cost)

    def trials(self, plan, *, parent_passes=False, child_passes=True):
        return tuple(self.trial(plan, key, child=is_child, passed=passed, cost=cost)
                     for key in plan.keys for is_child, passed, cost in (
                         (False, parent_passes, ResourceCost(5, 20, 10, 4)),
                         (True, child_passes, ResourceCost(3, 10, 5, 2)),
                     ))

    def report(self, plan=None, trials=None, screen=None):
        plan = plan or self.plan()
        return compare_assessment(plan, self.trials(plan) if trials is None else trials,
                                  screen or self.screen)

    def test_exact_conditions_and_case_keys_are_required(self):
        plan = self.plan()
        for field in ('inference_profile_sha256', 'policy_sha256', 'seed', 'budget'):
            value = {'seed': 17, 'budget': AdmissionBudget(1000, 100, 2, 61)}.get(field, 'a' * 64)
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.plan(child=replace(self.child, **{field: value}))
        trials = self.trials(plan)
        for bad in (replace(trials[0], key=replace(plan.keys[0], seed=99)),
                    replace(trials[0], key=replace(plan.keys[0], verifier_sha256='a' * 64)),
                    replace(trials[0], manifest=replace(plan.parent, seed=99)),
                    replace(trials[0], evaluation=replace(trials[0].evaluation, split=Split.LOCKED_HOLDOUT))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.report(plan, (bad, *trials[1:]))
        with self.assertRaises(ValueError):
            self.report(plan, (*trials, trials[0]))

    def test_noop_and_failed_screen_do_not_claim_improvement(self):
        report = self.report(self.plan(child=self.parent))
        self.assertEqual(report.mutation_state, MutationState.NO_OP)
        self.assertEqual(report.outcome, EvidenceOutcome.INCONCLUSIVE)
        for screen, state in ((Screen(True, False), MutationState.REJECTED),
                              (Screen(True, None), MutationState.PENDING)):
            with self.subTest(state=state):
                report = self.report(screen=screen)
                self.assertEqual(report.mutation_state, state)
                self.assertEqual(report.outcome, EvidenceOutcome.NOT_EVALUATED)

    def test_file_changes_reference_immutable_snapshot_entries(self):
        parent = identify((('agent/a.txt', b'old'), ('agent/b.py', b'unchanged'), ('agent/c.md', b'remove')))
        child = identify((('agent/a.txt', b'new'), ('agent/b.py', b'unchanged'), ('agent/d.py', b'added')))
        modified, removed, added = describe_changes(parent, child)
        self.assertEqual((modified.path, removed.path, added.path), ('agent/a.txt', 'agent/c.md', 'agent/d.py'))
        self.assertEqual((modified.before.sha256, modified.after.sha256),
                         (parent.files[0].sha256, child.files[0].sha256))
        self.assertIsNone(removed.after)
        self.assertIsNone(added.before)
        self.assertEqual(describe_changes(parent, parent), ())

    def test_observed_improvement_and_reproducible_paired_efficiency(self):
        plan = self.plan(repeats=3)
        trials = self.trials(plan)
        report = self.report(plan, trials)
        self.assertEqual(report, self.report(plan, reversed(trials)))
        self.assertEqual(report.outcome, EvidenceOutcome.OBSERVED_GAIN)
        self.assertEqual((report.task_count, report.pair_count), (4, 12))
        self.assertEqual(report.score_delta, 1)
        self.assertEqual(report.interval, (1, 1))
        self.assertEqual(report.pass_rate_delta, 1)
        self.assertEqual([(group.domain, group.task_count, group.score_delta) for group in report.domains],
                         [('browser', 2, 1), ('coding', 2, 1)])
        self.assertEqual(report.costs.parent.wall_seconds, 60)
        self.assertEqual(report.costs.child.completion_tokens, 60)
        self.assertEqual(report.costs.break_even_tasks(ResourceCost(12, 50, 20, 12)).wall_seconds, 6)

    def test_missing_failed_and_infrastructure_attempts_are_distinct(self):
        plan = self.plan()
        trials = self.trials(plan)
        incomplete = self.report(plan, trials[:-1])
        self.assertEqual(incomplete.missing_pairs, 1)
        self.assertEqual(incomplete.outcome, EvidenceOutcome.INCONCLUSIVE)
        aborted = replace(trials[1], evaluation=None, failure=Failure.INFRASTRUCTURE)
        excluded = self.report(plan, (trials[0], aborted, *trials[2:]))
        self.assertEqual(excluded.pair_count, 3)
        self.assertEqual(excluded.exclusions[0].reasons, (Failure.INFRASTRUCTURE,))
        self.assertEqual(excluded.outcome, EvidenceOutcome.INCONCLUSIVE)
        timeout = replace(aborted, failure=Failure.AGENT_TIMEOUT)
        counted = self.report(plan, (trials[0], timeout, *trials[2:]))
        self.assertEqual(counted.pair_count, 4)
        self.assertEqual(counted.exclusions, ())
        self.assertEqual(counted.score_delta, 0.75)
        self.assertEqual(counted.attempt_failures, ((Failure.AGENT_TIMEOUT, 1),))

    def test_noise_and_many_repetitions_of_one_task_remain_inconclusive(self):
        plan = self.plan(task_count=2, repeats=8)
        self.assertEqual(self.report(plan).outcome, EvidenceOutcome.INCONCLUSIVE)
        plan = self.plan(task_count=6)
        trials = tuple(self.trial(plan, key, child=is_child, passed=(i % 2 == int(is_child)))
                       for i, key in enumerate(plan.keys) for is_child in (False, True))
        report = self.report(plan, trials)
        self.assertEqual(report.outcome, EvidenceOutcome.INCONCLUSIVE)
        self.assertEqual(report.score_delta, 0)
        self.assertLess(report.interval[0], 0)
        self.assertGreater(report.interval[1], 0)
        self.assertIsNone(report.costs)

    def test_resampling_requires_resolution_for_adjusted_comparisons(self):
        plan = self.plan()
        plan = replace(plan, policy=ComparisonPolicy(minimum_tasks=3, minimum_effect=0.1,
                                                     bootstrap_samples=200, planned_comparisons=100))
        report = self.report(plan)
        self.assertEqual(report.task_count, 4)
        self.assertIsNone(report.interval)
        self.assertEqual(report.outcome, EvidenceOutcome.INCONCLUSIVE)

    def test_verified_gain_requires_independent_holdout_and_cannot_reach_training(self):
        train = self.report()
        self.assertEqual(review_mutation(train).outcome, EvidenceOutcome.OBSERVED_GAIN)
        holdout = self.report(self.plan(Split.LOCKED_HOLDOUT))
        review = review_mutation(train, holdout)
        self.assertEqual(review.outcome, EvidenceOutcome.VERIFIED_GAIN)
        self.assertIs(review.training_view(), train)
        regression_plan = self.plan(Split.LOCKED_HOLDOUT)
        regression = self.report(regression_plan, self.trials(regression_plan, parent_passes=True, child_passes=False))
        self.assertEqual(review_mutation(train, regression).outcome, EvidenceOutcome.REGRESSION)
        self.assertEqual(review_mutation(train, regression).training_view(), review.training_view())
        with self.assertRaises(ValueError):
            review_mutation(train, self.report(self.plan(Split.VALIDATION)))
        with self.assertRaises(ValueError):
            review_mutation(train, replace(holdout, planned_case_ids=train.planned_case_ids))
        with self.assertRaises(ValueError):
            review_mutation(holdout)

    def test_malformed_and_invalid_verifier_observations(self):
        plan = self.plan()
        original = self.trials(plan)
        invalid = replace(original[0], evaluation=Evaluation(plan.keys[0].case_id, plan.split,
                                                              Verdict.INVALID_OBSERVATION))
        report = self.report(plan, (invalid, *original[1:]))
        self.assertEqual(report.attempt_failures, ((Failure.VERIFIER, 1),))
        self.assertEqual(report.outcome, EvidenceOutcome.INCONCLUSIVE)
        with self.assertRaises(ValueError):
            self.report(plan, (replace(original[0], evaluation=replace(original[0].evaluation, score=float('nan'))),
                               *original[1:]))


if __name__ == '__main__':
    unittest.main()
