import unittest
from dataclasses import asdict, replace

from evolution_lab.evaluation import Split
from evolution_lab.experience import (
    ErrorClass,
    Finding,
    Tool,
    ToolStep,
    Trace,
    mine_experience,
    script_ast_fingerprint,
)


class ExperienceTests(unittest.TestCase):
    def trace(self, tag, steps, *, split=Split.TRAIN, approved=True):
        return Trace(tag * 64, split, approved, tuple(steps))

    def tool_chain(self):
        return (ToolStep(3, Tool.READ_FILE, 0.1, subject_sha256='1' * 64),
                ToolStep(5, Tool.EDIT_FILE, 0.7), ToolStep(8, Tool.RUN_CHECK, 1.5))

    def test_only_approved_training_is_mined_and_emits_exact_sources(self):
        first = self.trace('a', self.tool_chain())
        second = self.trace('b', tuple(replace(step, event=step.event + 20) for step in self.tool_chain()))
        hidden = self.trace('c', self.tool_chain(), split=Split.LOCKED_HOLDOUT)
        unapproved = self.trace('d', self.tool_chain(), approved=False)
        validation = self.trace('e', self.tool_chain(), split=Split.VALIDATION)
        expected = mine_experience([first, second])
        self.assertEqual(expected, mine_experience([second, unapproved, hidden, first, validation]))
        self.assertEqual(len(expected), 1)
        finding = expected[0]
        self.assertEqual(finding.kind, Finding.WORKFLOW)
        self.assertEqual(finding.tools, (Tool.READ_FILE, Tool.EDIT_FILE, Tool.RUN_CHECK))
        self.assertEqual(tuple((s.trace_sha256, s.events) for s in finding.sources),
                         (('a' * 64, (3, 5, 8)), ('b' * 64, (23, 25, 28))))
        self.assertEqual(finding.observed_seconds, 4.6)
        self.assertTrue(finding.validation)
        self.assertTrue(finding.regression_risk)
        self.assertNotIn('subject_sha256', str(asdict(finding)))

    def test_nonconsecutive_or_different_versions_do_not_claim_identical_reads(self):
        a = ToolStep(1, Tool.READ_FILE, 0.5, subject_sha256='1' * 64)
        b = replace(a, event=2, subject_sha256='2' * 64)
        edit = ToolStep(3, Tool.EDIT_FILE, 0.5)
        c = replace(a, event=4)
        self.assertEqual(mine_experience([self.trace('a', (a, b, edit, c))]), ())
        d = replace(a, event=5)
        findings = mine_experience([self.trace('a', (a, b, edit, c, d))])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].kind, Finding.REPEATED_READ)
        self.assertEqual(findings[0].sources[0].events, (4, 5))

    def test_error_loop_requires_three_same_failures_and_is_bounded_by_success(self):
        failure = ToolStep(1, Tool.RUN_CHECK, 1.2, error=ErrorClass.TIMEOUT)
        cases = tuple(replace(failure, event=i) for i in range(1, 4))
        suffix = (replace(failure, event=4, error=None), replace(failure, event=5))
        findings = mine_experience([self.trace('a', (*cases, *suffix))])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].kind, Finding.ERROR_LOOP)
        self.assertEqual(findings[0].error, ErrorClass.TIMEOUT)
        self.assertEqual(findings[0].sources[0].events, (1, 2, 3))

    def test_ast_matches_format_variants_and_repeated_success_keeps_source_only(self):
        one = script_ast_fingerprint('items = [1, 2]\n')
        same = script_ast_fingerprint('# comment\nitems=[1,2]\n')
        self.assertEqual(one, same)
        self.assertNotEqual(one, script_ast_fingerprint('items = [1, 3]\n'))
        a = ToolStep(1, Tool.RUN_CHECK, 2, script_sha256=one)
        unsuccessful = replace(a, error=ErrorClass.CHECK_FAILED)
        findings = mine_experience([self.trace('a', [a]), self.trace('b', [a]), self.trace('c', [unsuccessful])])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].kind, Finding.SCRIPT_REUSE)
        self.assertEqual(tuple(s.trace_sha256 for s in findings[0].sources), ('a' * 64, 'b' * 64))

    def test_invalid_fingerprints_and_trace_records_fail_closed(self):
        for bad in ('x =', ' ' * 9000, [], '\x00'):
            with self.subTest(bad=str(bad)[:8]), self.assertRaises(ValueError):
                script_ast_fingerprint(bad)
        for trace in (lambda: self.trace('a', (self.tool_chain()[0],) * 2),
                      lambda: self.trace('q', ()),
                      lambda: self.trace('c', (), split='train'),
                      lambda: self.trace('d', (), approved=1),
                      lambda: ToolStep(1, Tool.RUN_CHECK, float('nan')),
                      lambda: ToolStep(1, Tool.RUN_CHECK, 2, subject_sha256='..')):
            with self.assertRaises(ValueError):
                trace()
        first = self.trace('a', self.tool_chain())
        with self.assertRaises(ValueError):
            mine_experience([first, first])

    def test_workflow_requires_two_distinct_traces_and_successful_steps(self):
        chain = self.tool_chain()
        repeated = (*chain, *(replace(step, event=step.event + 12) for step in chain))
        broken = (chain[0], chain[1], replace(chain[2], error=ErrorClass.CHECK_FAILED))
        self.assertEqual(mine_experience([self.trace('a', repeated), self.trace('b', broken)]), ())

    def test_workflow_observed_duration_does_not_double_count_overlapping_events(self):
        repeated = tuple(ToolStep(index, Tool.RUN_CHECK, 1) for index in range(1, 7))
        finding, = mine_experience([self.trace('a', repeated), self.trace('b', repeated)])
        self.assertEqual(finding.occurrences, 4)
        self.assertEqual(finding.observed_seconds, 12)


if __name__ == '__main__':
    unittest.main()
