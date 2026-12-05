import tempfile
import unittest
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

from evolution_lab.control import ControlError, ControlLedger
from evolution_lab.run_manifest import AdmissionBudget, RunManifest


class RunManifestTests(unittest.TestCase):
    def setUp(self):
        self.budget = AdmissionBudget(token_limit=200, step_limit=25, max_jobs=2, wall_seconds=60)
        self.manifest = RunManifest(
            upstream_commit='a' * 40,
            candidate_sha256='b' * 64,
            model_checkpoint_sha256='c' * 64,
            inference_profile_sha256='d' * 64,
            benchmark_suite_sha256='e' * 64,
            environment_sha256='f' * 64,
            policy_sha256='1' * 64,
            seed=42,
            budget=self.budget,
        )
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.ledger = ControlLedger(Path(workspace.name) / 'ledger.db')

    def create(self, run_id, manifest, **overrides):
        limits = dict(token_limit=200, step_limit=25, max_jobs=2, wall_seconds=60)
        limits.update(overrides)
        return self.ledger.create(run_id, manifest=manifest, **limits)

    def test_round_trip_manifest_and_canonical_digest(self):
        first = self.create('first', self.manifest)
        second = self.create('second', replace(self.manifest))
        record = first['manifest']
        self.assertEqual(record['schema_version'], 1)
        self.assertEqual(record['seed'], 42)
        self.assertEqual(record['budget']['token_limit'], 200)
        self.assertEqual(self.ledger.view('first')['manifest'], record)
        self.assertEqual(first['manifest_hash'], second['manifest_hash'])
        self.assertEqual(first['manifest_hash'], self.manifest.sha256)

    def test_distinct_snapshot_suite_and_profile_produce_distinct_identity(self):
        first = self.create('first', self.manifest)
        for field in ('candidate_sha256', 'benchmark_suite_sha256', 'inference_profile_sha256'):
            with self.subTest(field=field):
                result = self.create(field, replace(self.manifest, **{field: '0' * 64}))
                self.assertNotEqual(first['manifest_hash'], result['manifest_hash'])

    def test_manifest_and_admitted_budget_must_match(self):
        with self.assertRaisesRegex(ControlError, 'manifest budget'):
            self.create('mismatch', self.manifest, max_jobs=1)
        with self.assertRaisesRegex(ControlError, 'unknown run'):
            self.ledger.view('mismatch')

    def test_declared_budget_does_not_override_host_limits(self):
        with self.assertRaisesRegex(ControlError, 'max_jobs'):
            self.create('above-host-cap', replace(self.manifest, budget=replace(self.budget, max_jobs=9)),
                        max_jobs=9)

    def test_rejects_malformed_and_mutable_fields(self):
        for changes in ({'upstream_commit': 'a' * 39}, {'candidate_sha256': 'G' * 64},
                        {'environment_sha256': 'local/path'}, {'seed': True}, {'budget': {}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.manifest, **changes)
        for changes in ({'max_jobs': 0}, {'step_limit': True}, {'wall_seconds': -1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.budget, **changes)
        with self.assertRaises(FrozenInstanceError):
            self.manifest.seed = 7

    def test_plain_manifest_creation_still_works(self):
        self.assertEqual(self.create('legacy', {'model': 'synthetic'})['manifest'], {'model': 'synthetic'})


if __name__ == '__main__':
    unittest.main()
