import unittest
from dataclasses import asdict

from evolution_lab.evaluation import (
    Check,
    PublicTask,
    Split,
    TrustedCase,
    Verdict,
    release_training_evidence,
    verify,
)


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.public_task = PublicTask(
            instructions="Close the example ticket and record its priority.",
            inputs=(("ticket", "DEMO-1"),),
        )
        self.checks = (
            Check("closed-independently", field="ticket_closed", expected=True, critical=True),
            Check("priority-saved", field="priority", expected=2, critical=False),
        )

    def case(self, split=Split.TRAIN):
        return TrustedCase(f"private-{split.value}", split, self.public_task, self.checks)

    def test_public_projection_contains_only_task_text_and_public_inputs(self):
        public = asdict(self.case(Split.LOCKED_HOLDOUT).public_task)
        self.assertEqual(public, {
            "schema_version": 1,
            "instructions": "Close the example ticket and record its priority.",
            "inputs": (("ticket", "DEMO-1"),),
        })

    def test_independent_observation_satisfies_all_named_checks(self):
        result = verify(self.case(), observed_state={"ticket_closed": True, "priority": 2})
        self.assertEqual(result.verdict, Verdict.PASS)
        self.assertEqual(result.score, 1.0)
        self.assertEqual([(check.name, check.critical, check.passed) for check in result.checks], [
            ("closed-independently", True, True),
            ("priority-saved", False, True),
        ])

    def test_critical_failure_blocks_pass_even_with_partial_score(self):
        result = verify(self.case(), observed_state={"ticket_closed": False, "priority": 2})
        self.assertEqual(result.verdict, Verdict.FAIL)
        self.assertEqual(result.score, 0.5)

    def test_optional_failure_retains_the_critical_pass_and_reduces_score(self):
        result = verify(self.case(), observed_state={"ticket_closed": True, "priority": 1})
        self.assertEqual(result.verdict, Verdict.PASS)
        self.assertEqual(result.score, 0.5)

    def test_booleans_and_integers_have_distinct_values(self):
        result = verify(self.case(), observed_state={"ticket_closed": 1, "priority": True})
        self.assertEqual(result.verdict, Verdict.FAIL)
        self.assertEqual(result.score, 0.0)

    def test_invalid_observation_has_no_score_or_check_results(self):
        for observed_state in (
            None,
            [True, 2],
            {"ticket_closed": True},
            {"ticket_closed": True, "priority": []},
            {"ticket_closed": True, "priority": 2, "score": 1.0},
            {"passed": True},
        ):
            with self.subTest(observed_state=observed_state):
                result = verify(self.case(), observed_state=observed_state)
                self.assertEqual(result.verdict, Verdict.INVALID_OBSERVATION)
                self.assertIsNone(result.score)
                self.assertEqual(result.checks, ())
                self.assertEqual(release_training_evidence([result]), ())

    def test_learning_receives_only_minimal_training_evidence(self):
        train = verify(self.case(), observed_state={"ticket_closed": False, "priority": 2})
        holdout = verify(self.case(Split.LOCKED_HOLDOUT), observed_state={"ticket_closed": True, "priority": 2})
        validation = verify(self.case(Split.VALIDATION), observed_state={"ticket_closed": True, "priority": 1})

        evidence = release_training_evidence([holdout, train, validation])
        self.assertEqual(evidence, release_training_evidence([train]))
        self.assertEqual([asdict(item) for item in evidence], [{
            "schema_version": 1,
            "case_id": "private-train",
            "passed": False,
            "score": 0.5,
        }])

    def test_rejects_case_with_no_critical_check(self):
        with self.assertRaises(ValueError):
            TrustedCase("a", Split.TRAIN, self.public_task, (self.checks[1],))

    def test_rejects_duplicate_check_names_and_untyped_split(self):
        with self.assertRaises(ValueError):
            TrustedCase("a", Split.TRAIN, self.public_task, (self.checks[0], self.checks[0]))
        with self.assertRaises(ValueError):
            TrustedCase("a", "train", self.public_task, self.checks)

    def test_rejects_mutable_inputs_and_check_values(self):
        with self.assertRaises(ValueError):
            PublicTask("Instructions", inputs=(("ticket", ["DEMO-1"]),))
        with self.assertRaises(ValueError):
            Check("critical", "count", expected={}, critical=True)
        with self.assertRaises(ValueError):
            TrustedCase("a", Split.TRAIN, self.public_task, list(self.checks))


if __name__ == "__main__":
    unittest.main()
