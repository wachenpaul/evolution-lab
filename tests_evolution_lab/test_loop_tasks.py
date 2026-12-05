import json
from pathlib import Path
import unittest

from evolution_lab.evaluation import Split
from evolution_lab.loop_tasks import DOMAINS, load_catalog, self_check

FIXTURES = Path(__file__).parent / 'fixtures' / 'loop_tasks'


class LoopTaskTests(unittest.TestCase):
    def setUp(self):
        [self.task] = load_catalog(FIXTURES)

    def test_reference_passes_and_starter_and_mutants_fail(self):
        report = self_check(self.task)
        self.assertEqual(report['problems'], [])
        self.assertEqual(report['reference'], '31/31')
        self.assertEqual(report['starter'], '0/31')
        self.assertNotEqual(report['mutants/integer-division'], '31/31')

    def test_challenge_holds_no_expected_results_and_is_seeded(self):
        challenge, expectation = self.task.challenge(1)
        again, _ = self.task.challenge(1)
        other, _ = self.task.challenge(2)
        self.assertEqual(challenge, again)
        self.assertNotEqual(challenge, other)
        body = json.loads(challenge)
        self.assertEqual(set(body), {'driver', 'cases', 'assets', 'case_timeout'})
        self.assertEqual(len(body['cases']), len(expectation.expected))

    def test_score_rejects_missing_forged_and_malformed_output(self):
        _, expectation = self.task.challenge(1)
        for output in (None, b'', b'not json', b'{"results": []}', b'{"results": {"x": {"observation": 1}}}'):
            score = expectation.score(output)
            self.assertFalse(score['passed'])
            self.assertEqual(score['cases_passed'], 0)
        crashed = {case['name']: {'error': 'boom'} for case in expectation.cases}
        self.assertEqual(expectation.score(json.dumps({'results': crashed}).encode())['cases_passed'], 0)

    def test_statement_and_repo_are_public_parts_only(self):
        paths = [path for path, _ in self.task.repo_files()]
        self.assertTrue(all(path.startswith('task/') for path in paths))
        self.assertFalse(any('reference' in path or 'check' in path or 'mutants' in path for path in paths))
        self.assertIn('every hidden case passes', self.task.statement())


class CatalogTests(unittest.TestCase):
    def test_catalog_is_valid_and_split_by_task(self):
        catalog = load_catalog()
        for task in catalog:
            self.assertIn(task.domain, DOMAINS)
            for part in ('statement.md', 'check.py', 'driver.py', 'repo', 'reference'):
                self.assertTrue((task.directory / part).exists(), f'{task.id}: {part}')
        for domain in {task.domain for task in catalog}:
            splits = {task.split for task in catalog if task.domain == domain}
            self.assertEqual(splits, {Split.TRAIN, Split.VALIDATION}, domain)



class ScoreTests(unittest.TestCase):
    def test_solved_beats_any_unsolved_and_progress_counts(self):
        from evolution_lab.dgm_loop import task_points
        self.assertEqual(task_points({'passed': True, 'cases_passed': 10, 'cases_total': 10}), 1.0)
        self.assertAlmostEqual(task_points({'passed': False, 'cases_passed': 9, 'cases_total': 10}), .45)
        self.assertGreater(task_points({'passed': False, 'cases_passed': 9, 'cases_total': 10}),
                           task_points({'passed': False, 'cases_passed': 2, 'cases_total': 10}))
        self.assertEqual(task_points({'passed': False, 'cases_passed': 0, 'cases_total': None}), 0.0)


if __name__ == '__main__':
    unittest.main()
