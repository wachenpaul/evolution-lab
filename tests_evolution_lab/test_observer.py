from pathlib import Path
import tempfile
import unittest

from evolution_lab.archive import ActivityArchive, ActivityDraft, ActivityKind
from evolution_lab.evaluation import Split
from evolution_lab.observer import SummaryStatus, summarize_training_activity


class ObserverTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.archive = ActivityArchive(Path(work.name), clock=lambda: 16)

    def event(self, kind, *, job='train-fixture', split=Split.TRAIN, turn=None, step=None):
        return self.archive.append(ActivityDraft('run', kind, job_id=job, turn_id=turn, split=split, step=step),
                                   payload=b'raw supervisor trace')

    def publish(self):
        self.event(ActivityKind.JOB_STARTED)
        self.event(ActivityKind.TOOL_CALL, turn='turn-1', step=1)
        self.event(ActivityKind.TOOL_RESULT, turn='turn-1', step=1)
        self.event(ActivityKind.JOB_FINISHED)
        self.archive.approve_training('run', 'train-fixture')

    def test_summary_cites_exact_approved_sources_and_never_uses_payloads(self):
        self.publish()
        summary = summarize_training_activity(self.archive, 'run')
        self.assertEqual(summary.status, SummaryStatus.COMPLETE)
        self.assertEqual(summary, summarize_training_activity(self.archive, 'run'))
        self.assertEqual([source.cursor for source in summary.sources], [1, 2, 3, 4])
        self.assertEqual(dict(summary.event_counts), {
            'job_started': 1, 'tool_call': 1, 'tool_result': 1, 'job_finished': 1,
        })
        self.assertNotIn('raw supervisor trace', str(summary))
        self.assertEqual(len(summary.source_sha256), 64)

    def test_approval_and_holdout_do_not_share_observer_inputs(self):
        self.event(ActivityKind.JOB_FINISHED, job='sealed-private', split=Split.LOCKED_HOLDOUT)
        self.event(ActivityKind.JOB_FINISHED, job='unused-train')
        self.assertEqual(summarize_training_activity(self.archive, 'run').status, SummaryStatus.UNAVAILABLE)
        self.publish()
        prior = summarize_training_activity(self.archive, 'run')
        self.event(ActivityKind.JOB_CANCELLED, job='other-holdout', split=Split.LOCKED_HOLDOUT)
        self.assertEqual(summarize_training_activity(self.archive, 'run'), prior)

    def test_bounded_summary_reports_partial_and_continues_at_next_cursor(self):
        self.publish()
        first = summarize_training_activity(self.archive, 'run', limit=2)
        self.assertEqual((first.status, first.next_cursor), (SummaryStatus.INCOMPLETE, 2))
        second = summarize_training_activity(self.archive, 'run', after=first.next_cursor, limit=2)
        self.assertEqual([source.cursor for source in second.sources], [3, 4])
        self.assertEqual((second.status, second.next_cursor), (SummaryStatus.COMPLETE, None))


if __name__ == '__main__':
    unittest.main()
