import io
import json
import unittest
from contextlib import redirect_stdout
from dataclasses import asdict

from evolution_lab.__main__ import main
from evolution_lab.benchmarks import Difficulty, Family
from evolution_lab.coding_fixtures import generate_coding_case
from evolution_lab.evaluation import Split, Verdict, release_training_evidence


class CodingFixturesTests(unittest.TestCase):
    def test_pinned_reference_pilot_executes_all_cases(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(['check-coding-fixtures']), 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report['cases'], 18)
        self.assertEqual(report['valid'], 18)
        self.assertEqual(report['negative_rejected'], 18)
        self.assertRegex(report['suite_sha256'], r'^[0-9a-f]{64}$')

    def test_public_contract_omits_private_instances_and_does_not_change_with_seed(self):
        first = generate_coding_case(Family.NORMALIZE_TAGS, Difficulty.L3, 42, Split.LOCKED_HOLDOUT)
        same = generate_coding_case(Family.NORMALIZE_TAGS, Difficulty.L3, 42, Split.LOCKED_HOLDOUT)
        other = generate_coding_case(Family.NORMALIZE_TAGS, Difficulty.L3, 43, Split.LOCKED_HOLDOUT)
        self.assertEqual(first.sha256, same.sha256)
        self.assertNotEqual(first.shard(), other.shard())
        self.assertEqual(asdict(first.public_task), asdict(other.public_task))
        self.assertNotIn('locked_holdout', first.shard().decode())
        self.assertNotIn(first.sha256, first.shard().decode())

    def test_evaluator_checks_each_observation_and_rejects_malformed_process_output(self):
        case = generate_coding_case(Family.INVOICE_CALCULATOR, Difficulty.L1, 0, Split.TRAIN)
        challenge = json.loads(case.shard())
        results = [sum(count * price for count, price, _ in example['lines']) for example in challenge['examples']]
        self.assertEqual(case.evaluate(json.dumps(results).encode()).verdict, Verdict.PASS)
        results[1] += 1
        assessed = case.evaluate(json.dumps(results).encode())
        self.assertEqual(assessed.verdict, Verdict.FAIL)
        self.assertEqual(assessed.score, 0.5)
        for output in (b'{"success":true}', b'[1]', b'[true,1]', b'[NaN,1]', b'\xff', b' ' * 65_537):
            with self.subTest(output=output[:10]):
                self.assertEqual(case.evaluate(output).verdict, Verdict.INVALID_OBSERVATION)

    def test_holdout_observation_never_reaches_learning_projection(self):
        case = generate_coding_case(Family.INVOICE_CALCULATOR, Difficulty.L1, 17, Split.LOCKED_HOLDOUT)
        challenge = json.loads(case.shard())
        response = [sum(count * price for count, price, _ in sample['lines']) for sample in challenge['examples']]
        verdict = case.evaluate(json.dumps(response).encode())
        self.assertIs(verdict.verdict, Verdict.PASS)
        self.assertEqual(release_training_evidence([verdict]), ())


if __name__ == '__main__':
    unittest.main()
