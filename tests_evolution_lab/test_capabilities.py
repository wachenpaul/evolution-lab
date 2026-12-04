import json
import unittest
from dataclasses import replace

from evolution_lab.capabilities import (
    CapabilityGraph,
    CapabilityKey,
    CapabilityKind,
    CapabilityManifest,
    CapabilityUsage,
    ComparisonArm,
    ExperimentMemory,
    ExperimentMode,
    HypothesisDecision,
    HypothesisVerdict,
    TrainingFinding,
    TrainingReference,
    comparable_arms,
)
from evolution_lab.evaluation import Evaluation, Split, TrainingEvidence, Verdict
from evolution_lab.run_manifest import AdmissionBudget, RunManifest


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        self.policy = 'a' * 64
        self.skill = CapabilityKey('summarize-fixture', 1)
        self.library = CapabilityKey('format-fixture', 2)
        self.ref = TrainingReference('b' * 64, 15, Split.TRAIN)
        self.formatting = CapabilityManifest(
            key=self.library, kind=CapabilityKind.LIBRARY, body_sha256='1' * 64,
            tests_sha256='2' * 64, reviewed_sha256='3' * 64, introduced_in_sha256='4' * 64,
            policy_sha256=self.policy,
        )
        self.summary = CapabilityManifest(
            key=self.skill, kind=CapabilityKind.SKILL, body_sha256='5' * 64,
            tests_sha256='6' * 64, reviewed_sha256='7' * 64, introduced_in_sha256='8' * 64,
            policy_sha256=self.policy, dependencies=(self.library,), sources=(self.ref,),
            inputs=('fixture-text',), tags=('editing', 'text'),
        )
        self.graph = CapabilityGraph(self.policy, (self.summary, self.formatting))

    def test_graph_digest_is_stable_across_manifest_order_and_replay(self):
        rebuilt = CapabilityGraph(self.policy, (self.formatting, self.summary))
        self.assertEqual(self.graph.sha256, rebuilt.sha256)
        self.assertEqual(self.graph.export(), rebuilt.export())
        self.assertEqual(self.graph.dependency_order, (self.library, self.skill))
        exported = json.loads(self.graph.export())
        self.assertEqual(exported['schema_version'], 1)
        self.assertEqual(exported['sha256'], self.graph.sha256)
        self.assertEqual([manifest['key']['name'] for manifest in exported['manifests']],
                         ['format-fixture', 'summarize-fixture'])

    def test_metadata_discovery_and_change_pin_contents(self):
        matched = self.graph.discover(kind=CapabilityKind.SKILL, tag='text')
        self.assertEqual(matched, (self.summary,))
        self.assertEqual(self.graph.discover(kind=CapabilityKind.TOOL), ())
        different = replace(self.summary, tests_sha256='d' * 64)
        self.assertNotEqual(self.graph.sha256, CapabilityGraph(self.policy, (different, self.formatting)).sha256)
        reordered = replace(self.summary, tags=tuple(reversed(self.summary.tags)))
        self.assertEqual(self.graph.sha256, CapabilityGraph(self.policy, (reordered, self.formatting)).sha256)

    def test_unknown_dependency_cycles_duplicate_versions_and_policy_mismatches_reject(self):
        wrong_policy = replace(self.formatting, policy_sha256='e' * 64)
        cycle = replace(self.formatting, dependencies=(self.skill,))
        for entries in ((self.summary,), (self.summary, cycle), (self.formatting, self.formatting),
                        (self.summary, wrong_policy)):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                CapabilityGraph(self.policy, entries)

    def test_manifests_require_immutable_pinned_provenance(self):
        for mutation in ({'body_sha256': '/local/path'}, {'reviewed_sha256': ''}, {'sources': [self.ref]},
                         {'dependencies': (self.library, self.library)}, {'kind': 'skill'}):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                replace(self.summary, **mutation)
        for split in (Split.VALIDATION, Split.LOCKED_HOLDOUT):
            with self.subTest(split=split), self.assertRaises(ValueError):
                replace(self.ref, split=split)

    def usage(self, evidence, *, run='9', count=2):
        return CapabilityUsage(self.graph.sha256, self.skill, run * 64, count, evidence)

    def test_usage_summary_is_training_only_reproducible_and_linked_to_graph(self):
        first = self.usage(TrainingEvidence('train-1', True, 0.8))
        second = self.usage(TrainingEvidence('train-2', False, 0.2), count=3)
        report = self.graph.report_usage((first, second))
        matching = next(item for item in report if item.key == self.skill)
        self.assertEqual((matching.cases, matching.passes, matching.invocations, matching.mean_score), (2, 1, 5, 0.5))
        self.assertEqual(self.graph.report_usage((second, first)), report)
        self.assertEqual(next(item for item in report if item.key == self.library).mean_score, None)
        for invalid in ((first, first), (replace(first, graph_sha256='0' * 64),),
                        (replace(first, key=CapabilityKey('unknown', 1)),)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.graph.report_usage(invalid)
        with self.assertRaises(ValueError):
            self.usage(Evaluation('holdout', Split.LOCKED_HOLDOUT, Verdict.PASS, 1))

    def test_experiment_memory_keeps_train_only_findings_and_reviews_distinct(self):
        finding = TrainingFinding('Repeated synthetic reads', (self.ref,))
        rejected = HypothesisDecision('a' * 64, HypothesisVerdict.REJECTED, 'd' * 64, 'e' * 64, Split.TRAIN)
        memory = ExperimentMemory(self.graph, (self.library,), (finding,), (rejected,))
        exported = json.loads(memory.export())
        self.assertEqual(exported['graph_sha256'], self.graph.sha256)
        self.assertEqual(exported['inherited'], [{'name': 'format-fixture', 'version': 2}])
        self.assertEqual(exported['findings'][0]['sources'][0]['split'], 'train')
        self.assertEqual(exported['hypotheses'][0]['verdict'], 'rejected')
        self.assertEqual(exported['hypotheses'][0]['evidence_split'], 'train')
        with self.assertRaises(ValueError):
            replace(memory, inherited=(CapabilityKey('missing', 1),))
        with self.assertRaises(ValueError):
            replace(rejected, evidence_split=Split.LOCKED_HOLDOUT)


class ExperimentComparisonTests(unittest.TestCase):
    def test_requires_matching_run_conditions_and_distinct_modes(self):
        baseline = RunManifest('a' * 40, 'b' * 64, 'c' * 64, 'd' * 64, 'e' * 64, 'f' * 64,
                               '0' * 64, 42, AdmissionBudget(100, 8, 1, 30))
        vanilla = ComparisonArm(ExperimentMode.VANILLA, baseline)
        full = ComparisonArm(ExperimentMode.FULL, replace(baseline, candidate_sha256='1' * 64))
        self.assertEqual(comparable_arms((full, vanilla)), (vanilla, full))
        for changed in ({'seed': 41}, {'benchmark_suite_sha256': '2' * 64},
                        {'inference_profile_sha256': '2' * 64}, {'budget': AdmissionBudget(99, 8, 1, 30)}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                comparable_arms((vanilla, replace(full, manifest=replace(baseline, **changed))))
        with self.assertRaises(ValueError):
            comparable_arms((vanilla, vanilla))


if __name__ == '__main__':
    unittest.main()
