import unittest
from dataclasses import replace

from evolution_lab.curriculum import (
    BenchmarkDraft,
    BenchmarkFactory,
    CurriculumCase,
    CurriculumEvidence,
    CurriculumPolicy,
    CurriculumSuite,
    Domain,
    FactoryDecision,
    FactoryState,
    FactoryValidation,
    FrontierAction,
    Pool,
    ResourceUse,
    allocate_budget,
    assess_frontier,
    remaining_budget,
)
from evolution_lab.evaluation import Check, Evaluation, PublicTask, Split, TrustedCase, Verdict, verify


class CurriculumBudgetTests(unittest.TestCase):
    def test_pool_and_domain_allocations_share_one_budget(self):
        plan = allocate_budget(100)
        self.assertEqual(dict(plan.pool_units), {
            Pool.REGRESSION: 20, Pool.FRONTIER: 50, Pool.EXPLORATION: 20, Pool.STRETCH: 10,
        })
        self.assertEqual(dict(plan.domain_units), {
            Domain.SOFTWARE: 35, Domain.LONG_HORIZON: 29, Domain.BROWSER: 24,
            Domain.VISUAL: 0, Domain.CROSS_ENVIRONMENT: 12,
        })
        self.assertEqual(dict(allocate_budget(100, vision_enabled=True).domain_units)[Domain.VISUAL], 15)
        for units in range(1, 200):
            candidate = allocate_budget(units)
            self.assertEqual(sum(dict(candidate.pool_units).values()), units)
            self.assertEqual(sum(dict(candidate.domain_units).values()), units)

    def test_each_charge_limits_both_dimensions_and_counts_once(self):
        plan = allocate_budget(100)
        used = (ResourceUse(Pool.REGRESSION, Domain.BROWSER, 12),
                ResourceUse(Pool.FRONTIER, Domain.BROWSER, 8))
        available = remaining_budget(plan, used)
        self.assertEqual(available.total_units, 80)
        self.assertEqual(dict(available.pool_units)[Pool.REGRESSION], 8)
        self.assertEqual(dict(available.domain_units)[Domain.BROWSER], 4)
        with self.assertRaisesRegex(ValueError, 'resource budget'):
            remaining_budget(plan, (*used, ResourceUse(Pool.FRONTIER, Domain.BROWSER, 5)))
        with self.assertRaisesRegex(ValueError, 'resource budget'):
            remaining_budget(plan, (*used, ResourceUse(Pool.REGRESSION, Domain.SOFTWARE, 9)))
        with self.assertRaisesRegex(ValueError, 'resource budget'):
            remaining_budget(plan, (ResourceUse(Pool.FRONTIER, Domain.VISUAL, 1),))


class FrontierTests(unittest.TestCase):
    def setUp(self):
        self.anchor = CurriculumCase('anchor', 'coding', 1, Split.TRAIN, 'a' * 64, anchor=True)
        self.fresh = tuple(
            CurriculumCase(f'case-{i}', 'coding', 1, Split.TRAIN, f'{i:064x}') for i in range(10)
        )
        self.validation = CurriculumCase('fresh-validation', 'coding', 1, Split.VALIDATION, 'b' * 64,
                                         validation_release_sha256='e' * 64)
        self.suite = CurriculumSuite('c' * 64, (self.anchor, *self.fresh, self.validation))

    def evidence(self, case, verdict=Verdict.PASS):
        fixture = TrustedCase(case.case_id, case.split, PublicTask('Apply the synthetic fixture step.'),
                              (Check('target reached', 'done', True),))
        state = {} if verdict is Verdict.INVALID_OBSERVATION else {'done': verdict is Verdict.PASS}
        return CurriculumEvidence(self.suite.sha256, case.case_sha256, verify(fixture, observed_state=state))

    def assess(self, records, *, policy=CurriculumPolicy()):
        return assess_frontier(self.suite, records, capability='coding', difficulty=1, policy=policy)

    def test_progress_requires_distinct_fresh_cases_and_keeps_anchor_separate(self):
        records = [self.evidence(self.anchor), *(self.evidence(case) for case in self.fresh[:7])]
        report = self.assess(records)
        self.assertEqual(report.action, FrontierAction.COLLECT_MORE)
        self.assertEqual((report.cases, report.passes, report.anchor_cases, report.anchor_passes), (7, 7, 1, 1))
        report = self.assess((*records, self.evidence(self.validation)))
        self.assertEqual(report.action, FrontierAction.ADVANCE)
        self.assertEqual(report.next_difficulty, 2)

    def test_no_holdout_or_unreleased_validation_can_enter(self):
        for split in (Split.VALIDATION, Split.LOCKED_HOLDOUT):
            with self.subTest(split=split), self.assertRaises(ValueError):
                CurriculumCase('private', 'coding', 1, split, 'f' * 64)
        with self.assertRaises(ValueError):
            CurriculumEvidence(self.suite.sha256, 'f' * 64,
                               Evaluation('private', Split.LOCKED_HOLDOUT, Verdict.PASS, 1))
        with self.assertRaises(ValueError):
            evidence = self.evidence(self.validation)
            self.assess((replace(evidence, result=replace(evidence.result, case_id='unknown')),))

    def test_invalid_result_and_work_in_another_suite_cannot_advance(self):
        valid = self.evidence(self.fresh[0])
        for forged in (replace(valid, suite_sha256='0' * 64), replace(valid, case_sha256='f' * 64),
                       replace(valid, result=replace(valid.result, split=Split.VALIDATION))):
            with self.subTest(forged=forged), self.assertRaises(ValueError):
                self.assess((forged,))
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            self.assess((valid, valid))
        invalid = self.evidence(self.fresh[1], Verdict.INVALID_OBSERVATION)
        report = self.assess((valid, invalid))
        self.assertEqual((report.cases, report.invalid_cases), (1, 1))
        self.assertEqual(report.action, FrontierAction.COLLECT_MORE)

    def test_inconsistent_verifier_checks_cannot_enter_evidence(self):
        valid = self.evidence(self.fresh[0])
        for result in (replace(valid.result, checks=()), replace(valid.result, score=0),
                       replace(valid.result, verdict=Verdict.FAIL)):
            with self.subTest(result=result), self.assertRaises(ValueError):
                replace(valid, result=result)

    def test_pilot_threshold_and_practice_use_verified_passes(self):
        for passes, target in ((9, FrontierAction.ADVANCE), (8, FrontierAction.STAY),
                               (4, FrontierAction.PRACTICE_SUBSKILLS)):
            records = tuple(self.evidence(case, Verdict.PASS if i < passes else Verdict.FAIL)
                            for i, case in enumerate(self.fresh))
            self.assertEqual(self.assess(records).action, target)
        capped = self.assess(tuple(self.evidence(case) for case in self.fresh),
                             policy=CurriculumPolicy(max_difficulty=1))
        self.assertEqual((capped.action, capped.next_difficulty), (FrontierAction.AT_CEILING, 1))

    def test_anchor_digest_pins_contents_across_suite_versions(self):
        self.assertEqual(self.suite.anchor_sha256, replace(self.suite, sha256='d' * 64).anchor_sha256)
        revised = replace(self.suite, cases=(replace(self.anchor, case_sha256='f' * 64), *self.fresh))
        self.assertNotEqual(self.suite.anchor_sha256, revised.anchor_sha256)
        with self.assertRaises(ValueError):
            CurriculumSuite('f' * 64, self.fresh)


class BenchmarkFactoryTests(unittest.TestCase):
    def setUp(self):
        self.factory = BenchmarkFactory()
        self.draft = BenchmarkDraft('catalog', 1, 'draft-author', 'b' * 64)
        self.valid = FactoryValidation(self.draft.sha256, 'fixture-verifier', 'a' * 64,
                                       'c' * 64, 'd' * 64, True, 3, 3, True)
        self.approve = FactoryDecision(self.draft.sha256, 'human-reviewer', 'd' * 64, True)

    def test_approval_is_a_separate_manual_step_after_independent_validation(self):
        self.assertEqual(self.factory.submit(self.draft).state, FactoryState.QUARANTINED)
        with self.assertRaises(ValueError):
            self.factory.decide(self.approve)
        self.assertEqual(self.factory.record_validation(self.valid).state, FactoryState.VALIDATED)
        self.assertEqual(self.factory.eligible(), ())
        self.assertEqual(self.factory.decide(self.approve).state, FactoryState.APPROVED)
        self.assertEqual(self.factory.eligible(), (self.draft,))

    def test_failed_checks_conflicts_and_unrelated_approvals_do_not_admit_draft(self):
        self.factory.submit(self.draft)
        with self.assertRaises(ValueError):
            self.factory.record_validation(replace(self.valid, validator=self.draft.author))
        failed_reports = (replace(self.valid, reference_passed=False, report_sha256='4' * 64),
                          replace(self.valid, negatives_rejected=2, report_sha256='5' * 64),
                          replace(self.valid, verifier_reviewed=False, report_sha256='6' * 64))
        for result in failed_reports:
            recorded = self.factory.record_validation(result)
            self.assertEqual(recorded.state, FactoryState.QUARANTINED)
            self.assertEqual(self.factory.record_validation(result), recorded)
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            self.factory.record_validation(replace(failed_reports[0], reference_passed=True))
        with self.assertRaises(ValueError):
            self.factory.decide(self.approve)
        self.assertEqual(self.factory.record_validation(self.valid).validation_attempts, (*failed_reports, self.valid))
        for decision in (replace(self.approve, reviewer=self.draft.author),
                         replace(self.approve, report_sha256='9' * 64)):
            with self.subTest(decision=decision), self.assertRaises(ValueError):
                self.factory.decide(decision)
        self.assertEqual(self.factory.eligible(), ())

    def test_rejection_and_version_conflict_require_a_new_draft(self):
        self.factory.submit(self.draft)
        with self.assertRaises(ValueError):
            self.factory.submit(replace(self.draft, specification_sha256='f' * 64))
        self.factory.record_validation(self.valid)
        self.assertEqual(self.factory.decide(replace(self.approve, approved=False)).state, FactoryState.REJECTED)
        with self.assertRaises(ValueError):
            self.factory.record_validation(self.valid)
        with self.assertRaises(ValueError):
            self.factory.decide(self.approve)
        self.assertEqual(self.factory.eligible(), ())


if __name__ == '__main__':
    unittest.main()
