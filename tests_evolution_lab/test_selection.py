import math
import unittest
from dataclasses import FrozenInstanceError, replace
from random import Random, SystemRandom

from evolution_lab.evaluation import Split
from evolution_lab.selection import ReviewedCandidate, select_parents


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.low = ReviewedCandidate('a' * 64, 0.2, 0, Split.TRAIN)
        self.high = ReviewedCandidate('b' * 64, 0.9, 3, Split.TRAIN)
        self.tie = ReviewedCandidate('c' * 64, 0.9, 1, Split.TRAIN)
        self.latest = ReviewedCandidate('d' * 64, 0.5, 0, Split.TRAIN)
        self.archive = (self.low, self.high, self.tie, self.latest)

    def test_empty_archive_and_zero_attempts(self):
        for method in ('random', 'score_prop', 'score_child_prop', 'best', 'latest', 'no_darwin'):
            with self.subTest(method=method):
                self.assertEqual(select_parents((), 3, method=method, rng=Random(1)), ())
                self.assertEqual(select_parents(self.archive, 0, method=method, rng=Random(1)), ())

    def test_best_is_descending_with_archive_order_for_equal_scores(self):
        self.assertEqual(select_parents(self.archive, 2, method='best', rng=Random(1)), (self.high, self.tie))

    def test_best_uses_seeded_replacement_for_remaining_attempts(self):
        ranked = (self.high, self.tie, self.latest, self.low)
        expected = ranked + tuple(Random(42).choices(ranked, k=3))
        self.assertEqual(select_parents(self.archive, 7, method='best', rng=Random(42)), expected)

    def test_latest_baseline_always_returns_one_parent_without_using_randomness(self):
        rng = Random(42)
        initial_state = rng.getstate()
        for method in ('latest', 'no_darwin'):
            with self.subTest(method=method):
                self.assertEqual(select_parents(self.archive, 4, method=method, rng=rng), (self.latest,))
        self.assertEqual(rng.getstate(), initial_state)

    def test_seeded_random_samples_with_replacement(self):
        expected = tuple(Random(42).choices(self.archive, k=8))
        self.assertEqual(select_parents(self.archive, 8, rng=Random(42)), expected)

    def test_weighted_strategies_follow_upstream_score_and_child_functions(self):
        score_weights = tuple(1 / (1 + math.exp(-10 * (entry.training_score - 0.5))) for entry in self.archive)
        child_weights = tuple(weight / (1 + entry.child_count) for weight, entry in zip(score_weights, self.archive))
        self.assertNotEqual(Random(42).choices(self.archive, weights=score_weights, k=20),
                            Random(42).choices(self.archive, weights=child_weights, k=20))
        for method, weights in (('score_prop', score_weights), ('score_child_prop', child_weights)):
            with self.subTest(method=method):
                expected = tuple(Random(42).choices(self.archive, weights=weights, k=20))
                self.assertEqual(select_parents(self.archive, 20, method=method, rng=Random(42)), expected)

    def test_candidates_are_immutable_and_require_training_provenance(self):
        with self.assertRaises(FrozenInstanceError):
            self.high.training_score = 0.1
        for split in (Split.VALIDATION, Split.LOCKED_HOLDOUT, 'train', None):
            with self.subTest(split=split), self.assertRaises(ValueError):
                replace(self.high, split=split)

    def test_rejects_malformed_candidate_state(self):
        for change in ({'snapshot_sha256': 'other'}, {'snapshot_sha256': 'A' * 64}, {'training_score': True},
                       {'training_score': float('nan')}, {'training_score': float('inf')}, {'training_score': 1.1},
                       {'child_count': True}, {'child_count': -1}, {'child_count': 0.5}, {'child_count': 2**128}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(self.high, **change)

    def test_rejects_duplicate_snapshots_unordered_candidates_and_bad_selection_arguments(self):
        with self.assertRaises(ValueError):
            select_parents((self.low, replace(self.low, training_score=0.3)), 1, rng=Random(42))
        with self.assertRaises(ValueError):
            select_parents({self.low}, 1, rng=Random(42))
        with self.assertRaises(ValueError):
            select_parents(({'training_score': 1},), 1, rng=Random(42))
        for attempts in (-1, True, 1.5):
            with self.subTest(attempts=attempts), self.assertRaises(ValueError):
                select_parents(self.archive, attempts, rng=Random(42))
        with self.assertRaises(ValueError):
            select_parents((), 1, method='unknown', rng=Random(42))
        with self.assertRaises(ValueError):
            select_parents(self.archive, 1, rng=SystemRandom())
