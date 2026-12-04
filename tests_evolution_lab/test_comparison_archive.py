import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path

from evolution_lab.__main__ import main
from evolution_lab.capabilities import ComparisonArm, ExperimentMode
from evolution_lab.comparison_archive import ArmTrial, ComparisonArchive, ComparisonStudy
from evolution_lab.evaluation import Evaluation, Split, Verdict
from evolution_lab.evidence import ComparisonPolicy, Trial, TrialKey
from evolution_lab.run_manifest import AdmissionBudget, RunManifest


class ComparisonArchiveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.database = Path(temporary.name) / 'comparisons.sqlite'
        self.store = ComparisonArchive(self.database)
        baseline = RunManifest('a' * 40, 'b' * 64, 'c' * 64, 'd' * 64, 'e' * 64, 'f' * 64,
                               '0' * 64, 42, AdmissionBudget(100, 8, 1, 30))
        arms = tuple(ComparisonArm(mode, replace(baseline, candidate_sha256=str(index + 1) * 64))
                     for index, mode in enumerate(ExperimentMode))
        keys = tuple(TrialKey(f'train-{i}', 'coding', '2' * 64, i, 0) for i in range(3))
        self.study = ComparisonStudy(arms, keys, ComparisonPolicy(minimum_tasks=2, planned_comparisons=3), '3' * 64)
        self.trials = tuple(
            ArmTrial(arm.mode, Trial(key, arm.manifest, False, self.evaluation(key, arm.mode)),
                     f'{index + 4:x}' * 64, 60 if arm.mode is not ExperimentMode.CURRICULUM else None)
            for index, arm in enumerate(arms) for key in keys
        )

    def evaluation(self, key, mode):
        passed = mode is not ExperimentMode.VANILLA
        return Evaluation(key.case_id, Split.TRAIN, Verdict.PASS if passed else Verdict.FAIL, float(passed))

    def test_persisted_study_and_reproducible_export(self):
        self.assertEqual(self.store.declare(self.study), self.study.sha256)
        exported = self.store.publish(self.study, self.trials)
        self.assertEqual(self.store.publish(self.study, tuple(reversed(self.trials))), exported)
        result = ComparisonArchive(self.database).export(self.study.sha256)
        self.assertEqual(result, exported)
        comparisons = result['report']['comparisons']
        self.assertEqual(len(comparisons), 3)
        self.assertEqual(comparisons[0]['evidence']['score_delta'], 1.0)
        self.assertEqual(result['plan']['operator_review_sha256'], '3' * 64)
        self.assertEqual(comparisons[0]['gpu']['arm_passes_per_gpu_hour'], 60)
        self.assertIsNone(comparisons[1]['gpu'])
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(['export-comparison', '--db', str(self.database), self.study.sha256]), 0)
        self.assertEqual(json.loads(output.getvalue()), exported)

    def test_requires_declaration_and_refuses_a_conflicting_replay(self):
        with self.assertRaises(ValueError):
            self.store.publish(self.study, self.trials)
        self.store.declare(self.study)
        first = self.store.publish(self.study, self.trials)
        altered = replace(self.trials[-1], gpu_seconds=30)
        with self.assertRaises(ValueError):
            self.store.publish(self.study, self.trials[:-1] + (altered,))
        self.assertEqual(self.store.export(self.study.sha256), first)

    def test_rejects_mismatched_trials_and_holdout_before_publication(self):
        self.store.declare(self.study)
        target = self.trials[-1]
        foreign = replace(target.trial, manifest=self.study.arms[0].manifest)
        holdout = replace(target.trial, evaluation=replace(target.trial.evaluation, split=Split.LOCKED_HOLDOUT))
        with self.assertRaises(ValueError):
            replace(target, trial=holdout)
        for invalid in (self.trials[:-1], self.trials + (target,),
                        self.trials[:-1] + (replace(target, trial=foreign),)):
            with self.subTest(length=len(invalid)), self.assertRaises(ValueError):
                self.store.publish(self.study, invalid)


if __name__ == '__main__':
    unittest.main()
