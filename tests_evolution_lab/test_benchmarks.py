import unittest
from dataclasses import asdict, replace
from decimal import Decimal, ROUND_HALF_UP
from unittest.mock import patch

from evolution_lab import benchmarks
from evolution_lab.benchmarks import (
    BenchmarkError,
    CaseRequest,
    Difficulty,
    Family,
    REFERENCE_DIFFICULTIES,
    build_suite,
    generate_case,
    run_reference,
)
from evolution_lab.evaluation import Split, Verdict, release_training_evidence


class BenchmarkTests(unittest.TestCase):
    def case(self, family, difficulty=Difficulty.L3, seed=7, split=Split.TRAIN):
        return generate_case(CaseRequest(family, difficulty, seed, split))

    def test_reference_passes_all_families_tiers_and_multiple_seeds(self):
        self.assertEqual(len(Family), 5)
        suite = build_suite(CaseRequest(family, difficulty, seed, Split.TRAIN)
                            for family in Family for difficulty in REFERENCE_DIFFICULTIES for seed in (7, 42, 105))
        self.assertEqual(len(suite.cases), 45)
        self.assertEqual(suite.sha256, "e1395d14c6cd356b27e0f68c1400e58d3183bfdeddbcd0023a234e4eb7d08228")
        for case in suite.cases:
            with self.subTest(request=case.request):
                result = run_reference(case)
                self.assertEqual(result.verdict, Verdict.PASS)
                self.assertEqual(result.score, 1.0)
                self.assertEqual(case.evaluate(case.open_session()).verdict, Verdict.FAIL)

    def test_case_generation_and_suite_fingerprint_are_reproducible(self):
        smaller = CaseRequest(Family.NORMALIZE_TAGS, Difficulty.L1, 7, Split.TRAIN)
        larger = CaseRequest(Family.NORMALIZE_TAGS, Difficulty.L3, 42, Split.TRAIN)
        first = build_suite([smaller, larger])
        second = build_suite([larger, smaller])
        self.assertEqual(first, second)
        self.assertEqual(len(first.sha256), 64)
        self.assertEqual(len(first.cases), 2)
        self.assertNotEqual(first.sha256, build_suite([smaller]).sha256)
        self.assertEqual(generate_case(larger), generate_case(larger))
        self.assertNotEqual(generate_case(larger).public_task, generate_case(smaller).public_task)

    def test_split_reuse_duplicate_empty_and_invalid_requests_are_rejected(self):
        train = CaseRequest(Family.ISSUE_TRIAGE, Difficulty.L1, 7, Split.TRAIN)
        conflict = CaseRequest(Family.ISSUE_TRIAGE, Difficulty.L2, 7, Split.LOCKED_HOLDOUT)
        for requests in ([], [train, train], [train, conflict]):
            with self.subTest(requests=requests), self.assertRaises(BenchmarkError):
                build_suite(requests)
        for seed in (True, -1, 1 << 64):
            with self.subTest(seed=seed), self.assertRaises(BenchmarkError):
                self.case(Family.ISSUE_TRIAGE, seed=seed)

    def test_suite_rejects_an_invalid_reference_or_pre_solved_initial_state(self):
        case = self.case(Family.NORMALIZE_TAGS)
        for broken in (replace(case, _reference=()),
                       replace(case, _initial=(("normalized_labels", case._reference[0][1]),))):
            with self.subTest(initial=broken._initial), self.assertRaises(BenchmarkError):
                with patch.dict(benchmarks._GENERATORS, {Family.NORMALIZE_TAGS: lambda _: broken}):
                    build_suite([case.request])

    def test_public_projection_and_learning_do_not_disclose_private_cases(self):
        train = self.case(Family.ISSUE_TRIAGE, seed=1)
        validation = self.case(Family.ISSUE_TRIAGE, seed=2, split=Split.VALIDATION)
        holdout = self.case(Family.ISSUE_TRIAGE, seed=3, split=Split.LOCKED_HOLDOUT)
        suite = build_suite(CaseRequest(Family.ISSUE_TRIAGE, Difficulty.L3, seed, split)
                            for seed, split in [(1, Split.TRAIN), (2, Split.VALIDATION), (3, Split.LOCKED_HOLDOUT)])
        self.assertEqual(suite.training_tasks, (train.public_task,))
        self.assertEqual(set(asdict(holdout.public_task)), {"schema_version", "instructions", "inputs"})
        self.assertEqual(set(holdout.open_session().observe()), {"owner", "priority", "review_note", "status"})
        all_results = [run_reference(case) for case in (validation, holdout, train)]
        self.assertEqual(release_training_evidence(all_results), release_training_evidence(all_results[-1:]))

    def test_tags_reject_duplicate_wrong_order_and_accept_canonical_data(self):
        case = self.case(Family.NORMALIZE_TAGS)
        session = case.open_session()
        labels = dict(case.public_task.inputs)["labels"].lower().replace(" ", "").split(",")
        self.assertGreater(len(labels), len(set(labels)))
        session.apply("submit_labels", ",".join(labels))
        self.assertEqual(case.evaluate(session).verdict, Verdict.FAIL)
        session.apply("submit_labels", ",".join(sorted(set(labels))))
        self.assertEqual(case.evaluate(session).verdict, Verdict.PASS)

    def test_invoice_uses_consistent_subtotal_discount_and_tax(self):
        case = self.case(Family.INVOICE_CALCULATOR)
        session = case.open_session()
        inputs = dict(case.public_task.inputs)
        pairs = (map(int, entry.split("x")) for entry in inputs["line_items"].split(";"))
        subtotal = sum(quantity * price for quantity, price in pairs)
        after_discount = subtotal - inputs["discount_cents"]
        total = Decimal(after_discount) * (1 + Decimal(inputs["tax_percent"]) / 100)
        total = int(total.to_integral_value(rounding=ROUND_HALF_UP))
        with self.assertRaises(BenchmarkError):
            session.apply("submit_total", total)
        session.apply("submit_subtotal", subtotal)
        session.apply("submit_total", total + 1)
        self.assertEqual(case.evaluate(session).verdict, Verdict.FAIL)
        session.apply("submit_total", total)
        self.assertEqual(case.evaluate(session).verdict, Verdict.PASS)

    def test_browser_action_order_invalid_inputs_and_session_reset(self):
        case = self.case(Family.ISSUE_TRIAGE)
        session = case.open_session()
        initial = session.observe()
        for action, value in (("prioritize", "high"), ("attach_review", "anything"),
                              ("navigate", "other-board"), ("claim", True)):
            with self.subTest(action=action), self.assertRaises(BenchmarkError):
                session.apply(action, value)
            self.assertEqual(session.observe(), initial)
        initial["owner"] = "tampered"
        self.assertIsNone(session.observe()["owner"])
        session.apply("claim", dict(case.public_task.inputs)["assignee"])
        self.assertIsNone(case.open_session().observe()["owner"])
        with self.assertRaises(BenchmarkError):
            self.case(Family.ISSUE_TRIAGE, seed=8).evaluate(session)

    def test_calendar_rejects_conflict_and_requires_earliest_common_booking(self):
        case = self.case(Family.CALENDAR_BOOKING)
        inputs = dict(case.public_task.inputs)
        room = {int(hour) for hour in inputs["room_busy_hours"].split(",") if hour}
        attendee = {int(hour) for hour in inputs["attendee_busy_hours"].split(",") if hour}
        duration = inputs["duration_hours"]
        valid = [hour for hour in range(inputs["window_start"], inputs["window_end"] - duration + 1)
                 if not set(range(hour, hour + duration)).intersection(room | attendee)]
        self.assertTrue(room and attendee)
        self.assertGreaterEqual(duration, 2)
        session = case.open_session()
        with self.assertRaises(BenchmarkError):
            session.apply("book_start", inputs["window_start"])
        earliest = min(valid)
        if len(valid) > 1:
            session.apply("book_start", max(valid))
            self.assertEqual(case.evaluate(session).verdict, Verdict.FAIL)
        session.apply("book_start", earliest)
        self.assertEqual(case.evaluate(session).verdict, Verdict.PASS)

    def test_mixed_case_gates_workflow_and_independently_checks_note(self):
        case = self.case(Family.RELEASE_HANDOFF)
        session = case.open_session()
        with self.assertRaises(BenchmarkError):
            session.apply("mark_ready", True)
        session.apply("save_release_note", "All done")
        session.apply("request_review", True)
        session.apply("mark_ready", True)
        result = case.evaluate(session)
        self.assertEqual(result.verdict, Verdict.FAIL)
        self.assertTrue(any(check.name == "ready" and check.passed for check in result.checks))
        self.assertTrue(any(check.name == "release-note" and not check.passed for check in result.checks))

    def test_editing_the_note_invalidates_review_and_readiness(self):
        case = self.case(Family.RELEASE_HANDOFF)
        session = case.open_session()
        inputs = dict(case.public_task.inputs)
        note = (f"{inputs['version']}: [{inputs['component']}] {inputs['issue_title']} "
                f"({inputs['passed_tests']} tests)")
        session.apply("save_release_note", "All done")
        session.apply("request_review", True)
        session.apply("mark_ready", True)
        session.apply("save_release_note", note)
        self.assertIsNone(session.observe()["review_requested"])
        self.assertIsNone(session.observe()["ready"])
        self.assertEqual(case.evaluate(session).verdict, Verdict.FAIL)
        session.apply("request_review", True)
        session.apply("mark_ready", True)
        session.apply("save_release_note", note)
        self.assertEqual(case.evaluate(session).verdict, Verdict.PASS)

    def test_advanced_handoff_is_seeded_and_has_positive_and_negative_reference_cases(self):
        plans = tuple(CaseRequest(Family.RELEASE_HANDOFF, level, seed, Split.TRAIN)
                      for level in (Difficulty.L4, Difficulty.L5, Difficulty.L6) for seed in (7, 42, 105))
        suite = build_suite(plans)
        self.assertEqual(len(suite.cases), 9)
        self.assertEqual(suite.sha256, build_suite(reversed(plans)).sha256)
        self.assertEqual({dict(case.public_task.inputs)['failed_checks'] for case in suite.cases
                          if case.request.difficulty is Difficulty.L6}, {0, 1})
        with self.assertRaises(BenchmarkError):
            self.case(Family.ISSUE_TRIAGE, Difficulty.L6)
        for case in suite.cases:
            self.assertEqual(run_reference(case).verdict, Verdict.PASS)
            self.assertEqual(case.evaluate(case.open_session()).verdict, Verdict.FAIL)

    def test_advanced_review_calendar_and_failure_state_are_independently_verified(self):
        case = self.case(Family.RELEASE_HANDOFF, Difficulty.L6, seed=7)
        session = case.open_session()
        with self.assertRaises(BenchmarkError):
            session.apply('close_handoff', 'deferred')
        for name, value in case._reference:
            session.apply(name, value)
        self.assertEqual(case.evaluate(session).verdict, Verdict.PASS)
        slot = dict(case.public_task.inputs)['window_start'] + 2
        session.apply('schedule_window', slot)
        self.assertEqual(case.evaluate(session).verdict, Verdict.FAIL)
        session.apply('record_checks', 0)
        self.assertIsNone(session.observe()['reviewed'])
        self.assertIsNone(session.observe()['reserved_start'])
        self.assertIsNone(session.observe()['disposition'])


if __name__ == "__main__":
    unittest.main()
