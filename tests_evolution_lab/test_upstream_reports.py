from contextlib import redirect_stdout
from dataclasses import replace
import hashlib
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from evolution_lab.__main__ import main
from evolution_lab.evaluation import Split, release_training_evidence
from evolution_lab.evidence import AssessmentPlan, ComparisonPolicy, Failure, Screen, compare_assessment
from evolution_lab.run_manifest import AdmissionBudget, RunManifest
from evolution_lab.upstream_reports import ExternalCaseOutcome, ExternalSuite, ReportPlan, ReportReceipt, import_report, manifest_sha256


CASES = ('fixture-ambiguous', 'fixture-empty', 'fixture-error', 'fixture-infra', 'fixture-missing', 'fixture-pass', 'fixture-wrong')


def sample_report(suite):
    report = {'schema_version': 2, 'total_instances': len(CASES),
              'submitted_ids': [case for case in CASES if case != 'fixture-missing'],
              'completed_ids': ['fixture-pass', 'fixture-wrong', 'fixture-infra', 'fixture-ambiguous'],
              'resolved_ids': ['fixture-pass'], 'unresolved_ids': ['fixture-wrong', 'fixture-infra', 'fixture-ambiguous'],
              'empty_patch_ids': ['fixture-empty'], 'error_ids': ['fixture-error'], 'incomplete_ids': ['fixture-missing'],
              'unstopped_containers': [], 'unstopped_instances': 0, 'unremoved_images': []}
    if suite is ExternalSuite.SWE_BENCH:
        report['completed_ids'].append('fixture-error')
        report['infra_failure_ids'] = ['fixture-infra']
        report['ambiguous_failure_ids'] = ['fixture-ambiguous']
    for key in ('submitted', 'completed', 'resolved', 'unresolved', 'empty_patch', 'error', 'infra_failure', 'ambiguous_failure'):
        if f'{key}_ids' in report:
            report[f'{key}_instances'] = len(report[f'{key}_ids'])
    return report


def plan_for(suite):
    return ReportPlan(suite, '1' * 40, '2' * 64, '3' * 64, '4' * 64, '5' * 64, Split.LOCKED_HOLDOUT, CASES)


def raw(document):
    return json.dumps(document).encode()


def digest(contents):
    return hashlib.sha256(contents).hexdigest()


class UpstreamReportTests(unittest.TestCase):
    def test_swe_bench_distinguishes_infra_empty_and_corrupt_evidence(self):
        suite = ExternalSuite.SWE_BENCH
        content = raw(sample_report(suite))
        result = import_report(plan_for(suite), content, digest(content))
        by_case = dict(result.outcomes)
        self.assertEqual(by_case['fixture-pass'], ExternalCaseOutcome.RESOLVED)
        self.assertEqual(by_case['fixture-empty'], ExternalCaseOutcome.EMPTY_PATCH)
        self.assertEqual(by_case['fixture-ambiguous'], ExternalCaseOutcome.AMBIGUOUS)
        self.assertEqual(by_case['fixture-infra'], ExternalCaseOutcome.INFRASTRUCTURE)
        self.assertEqual(by_case['fixture-error'], ExternalCaseOutcome.ERROR)
        self.assertEqual(by_case['fixture-missing'], ExternalCaseOutcome.INCOMPLETE)
        self.assertEqual(by_case['fixture-wrong'], ExternalCaseOutcome.UNRESOLVED)
        self.assertNotIn('fixture-pass', json.dumps(result.summary()))

    def test_polyglot_evidence_uses_the_protected_paired_evaluator(self):
        plan = plan_for(ExternalSuite.POLYGLOT)
        content = raw(sample_report(plan.suite))
        result = import_report(plan, content, digest(content))
        parent = RunManifest('1' * 40, '9' * 64, '2' * 64, '3' * 64, plan.sha256, plan.environment_sha256,
                             '4' * 64, 0, AdmissionBudget(1, 1, 1, 30))
        child = replace(parent, candidate_sha256='8' * 64)
        pairs = AssessmentPlan(parent, child, plan.split, plan.keys(), ComparisonPolicy())
        receipt = ReportReceipt(plan.sha256, digest(content), manifest_sha256(parent))
        parent_trials = result.trials(parent, receipt, child=False)
        child_trials = result.trials(child, replace(receipt, run_manifest_sha256=manifest_sha256(child)), child=True)
        comparison = compare_assessment(pairs, parent_trials + child_trials, Screen(True, True))
        self.assertEqual(comparison.missing_pairs, 1)
        self.assertEqual(comparison.pair_count, 5)
        self.assertEqual(comparison.exclusions[0].reasons, (Failure.VERIFIER, Failure.VERIFIER))
        self.assertEqual(release_training_evidence(trial.evaluation for trial in parent_trials
                                                   if trial.evaluation is not None), ())
        with self.assertRaises(ValueError):
            result.trials(replace(parent, environment_sha256='7' * 64), receipt, child=False)
        with self.assertRaises(ValueError):
            result.trials(child, receipt, child=True)

    def test_digest_mismatch_and_duplicate_json_fields_fail_closed(self):
        plan = plan_for(ExternalSuite.POLYGLOT)
        content = raw(sample_report(plan.suite))
        with self.assertRaises(ValueError):
            import_report(plan, content, '0' * 64)
        duplicate = content[:-1] + b', "resolved_ids": []}'
        with self.assertRaises(ValueError):
            import_report(plan, duplicate, digest(duplicate))

    def test_rejects_foreign_ids_overlaps_bad_counters_and_unretired_containers(self):
        plan = plan_for(ExternalSuite.SWE_BENCH)
        for update in ({'resolved_ids': ['foreign']}, {'unresolved_ids': ['fixture-pass']}, {'resolved_instances': True},
                       {'unstopped_containers': ['synthetic']}, {'completed_ids': []}, {'infra_failure_ids': ['fixture-pass']}):
            with self.subTest(update=update):
                content = raw(dict(sample_report(plan.suite), **update))
                with self.assertRaises(ValueError):
                    import_report(plan, content, digest(content))

    def test_cli_summary_uses_both_retained_digests_and_omits_raw_metadata(self):
        plan = plan_for(ExternalSuite.POLYGLOT)
        document = dict(sample_report(plan.suite), extra_private_metadata='/host/private')
        report = raw(document)
        with TemporaryDirectory() as work, redirect_stdout(StringIO()) as output:
            root = Path(work)
            specification, receipt = root / 'plan.json', root / 'report.json'
            specification.write_bytes(plan.export())
            receipt.write_bytes(report)
            self.assertEqual(main(['inspect-upstream-report', '--plan', str(specification), '--plan-sha256', plan.sha256,
                                   '--report', str(receipt), '--report-sha256', digest(report)]), 0)
            self.assertNotIn('private', output.getvalue())
            self.assertNotIn('fixture-pass', output.getvalue())
            self.assertEqual(json.loads(output.getvalue())['counts']['resolved'], 1)


if __name__ == '__main__':
    unittest.main()
