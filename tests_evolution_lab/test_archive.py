import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from evolution_lab.archive import (
    ActivityArchive,
    ActivityDraft,
    ActivityKind,
    ArchiveError,
    ArchiveLimits,
    BlobRef,
)
from evolution_lab.evaluation import Split


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.archive = ActivityArchive(self.directory, clock=lambda: 99.0)

    def draft(self, kind=ActivityKind.TOOL_RESULT, *, split=Split.TRAIN, job='job-1', turn='turn-1'):
        return ActivityDraft('run-1', kind, job_id=job, turn_id=turn,
                             generation_id='candidate', step=5 if turn is not None else None, split=split)

    def terminal(self, job='job-1', split=Split.TRAIN):
        return self.draft(ActivityKind.JOB_FINISHED, job=job, turn=None, split=split)

    def test_atomically_publishes_exact_bytes_and_deduplicates_content(self):
        original = b'fixture\x00\xff'
        first = self.archive.append(self.draft(), payload=original)
        second = self.archive.append(self.draft(), payload=original)
        third = self.archive.append(self.draft(), payload=first.blob)
        self.assertEqual(first.blob, second.blob)
        self.assertEqual(second.blob, third.blob)
        self.assertEqual(self.archive.read_blob(first.blob), original)
        self.assertEqual(self.archive.usage().blob_bytes, len(original))
        self.assertEqual(self.archive.usage().blobs, 1)
        self.assertEqual(self.archive.usage().events, 3)
        with sqlite3.connect(self.directory / ActivityArchive.DATABASE) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
        reopened = ActivityArchive(self.directory, clock=lambda: 100.0)
        self.assertEqual(reopened.trusted_replay('run-1'), (first, second, third))
        self.assertEqual(reopened.read_blob(first.blob), original)

    def test_default_archive_has_no_storage_cap(self):
        archive = ActivityArchive(self.directory, clock=lambda: 100.0)
        payload = bytes(range(256)) * (8 * 1024 + 1)
        stored = archive.append(self.draft(), payload=payload)
        self.assertEqual(archive.read_blob(stored.blob), payload)
        self.assertGreater(stored.blob.size, 2 * 1024 * 1024)

    def test_refusal_is_atomic_for_missing_refs_wrong_size_and_over_quota(self):
        limited = ActivityArchive(self.directory, limits=ArchiveLimits(max_blob_bytes=4,
                                                                       max_total_blob_bytes=5, max_events=2))
        first = limited.append(self.draft(), payload=b'1234')
        for bad in (BlobRef('a' * 64, 4), BlobRef(first.blob.sha256, 1), b'12345', b'56'):
            with self.subTest(payload=bad), self.assertRaises(ArchiveError):
                limited.append(self.draft(), payload=bad)
        self.assertEqual(limited.usage().blob_bytes, 4)
        self.assertEqual(limited.usage().events, 1)
        self.assertEqual(limited.append(self.draft(), payload=b'5').sequence, 2)
        with self.assertRaises(ArchiveError):
            limited.append(self.draft(), payload=b'1234')
        self.assertEqual(limited.usage().blob_bytes, 5)
        self.assertEqual(limited.usage().events, 2)

    def test_public_replay_uses_its_own_cursor_and_contains_no_raw_reference(self):
        self.archive.append(ActivityDraft('run-1', ActivityKind.RUN_STARTED))
        private = self.archive.append(self.draft(split=Split.LOCKED_HOLDOUT, job='hidden'), payload=b'private')
        self.archive.append(self.draft(split=Split.VALIDATION, job='validation'), payload=b'private validation')
        visible = self.archive.append(self.draft(), payload=b'public fixture')
        first_page = self.archive.replay('run-1', limit=1)
        second_page = self.archive.replay('run-1', after=first_page[0].cursor, limit=1)
        self.assertEqual([event.cursor for event in (*first_page, *second_page)], [1, 2])
        self.assertEqual(second_page[0].job_id, 'job-1')
        self.assertEqual(second_page[0].turn_id, 'turn-1')
        self.assertEqual(second_page[0].step, 5)
        self.assertEqual(second_page[0].occurred_at, 99.0)
        self.assertEqual(self.archive.replay('run-1', after=2), ())
        public = asdict(second_page[0])
        self.assertNotIn('sequence', public)
        self.assertNotIn('blob', public)
        self.assertNotIn(private.blob.sha256, str(public))
        self.assertNotIn(visible.blob.sha256, str(public))
        self.assertEqual([event.sequence for event in self.archive.trusted_replay('run-1', after=1)], [2, 3, 4])

    def test_train_approval_is_terminal_one_time_and_keeps_cursors_ordered(self):
        self.archive.append(self.draft(), payload=b'first job')
        with self.assertRaises(ArchiveError):
            self.archive.approve_training('run-1', 'job-1')
        self.archive.append(self.draft(job='job-2'))
        self.archive.append(self.terminal(job='job-2'))
        self.archive.append(self.terminal(job='holdout', split=Split.LOCKED_HOLDOUT))
        self.assertEqual(self.archive.replay_training('run-1'), ())
        self.archive.approve_training('run-1', 'job-2')
        early = self.archive.replay_training('run-1')
        self.assertEqual([(event.cursor, event.job_id) for event in early], [(1, 'job-2'), (2, 'job-2')])
        self.archive.append(self.terminal())
        self.archive.approve_training('run-1', 'job-1')
        self.archive.append(self.draft(ActivityKind.OBSERVER_SUMMARY), payload=b'later summary')
        self.archive.approve_training('run-1', 'job-1')
        self.assertEqual([(event.cursor, event.job_id) for event in self.archive.replay_training('run-1', after=2)],
                         [(3, 'job-1'), (4, 'job-1')])
        with self.assertRaises(ArchiveError):
            self.archive.approve_training('run-1', 'holdout')
        self.assertEqual(self.archive.replay_training('run-1', after=4), ())

    def test_cross_split_job_reuse_rejected_without_new_blob_or_event(self):
        self.archive.append(self.draft(split=Split.LOCKED_HOLDOUT), payload=b'held')
        with self.assertRaises(ArchiveError):
            self.archive.append(self.draft(), payload=b'disguised material')
        self.assertEqual(self.archive.usage().blob_bytes, 4)
        self.assertEqual(self.archive.usage().events, 1)
        self.assertEqual(self.archive.replay('run-1'), ())

    def test_corrupt_content_is_rejected_on_reuse_and_read(self):
        first = self.archive.append(self.draft(), payload=b'original')
        with sqlite3.connect(self.directory / ActivityArchive.DATABASE) as db:
            db.execute('UPDATE blobs SET body=?', (b'altered!',))
        with self.assertRaises(ArchiveError):
            self.archive.read_blob(first.blob)
        with self.assertRaises(ArchiveError):
            self.archive.append(self.draft(), payload=first.blob)
        with self.assertRaises(ArchiveError):
            self.archive.append(self.draft(), payload=b'original')
        self.assertEqual(self.archive.usage().events, 1)

    def test_invalid_provenance_and_replay_bounds_fail_closed(self):
        for invalid in (lambda: ActivityDraft('../outside', ActivityKind.RUN_STARTED),
                        lambda: ActivityDraft('run-1', ActivityKind.TOOL_RESULT, turn_id='turn'),
                        lambda: ActivityDraft('run-1', ActivityKind.JOB_FINISHED, job_id='job'),
                        lambda: ActivityDraft('run-1', ActivityKind.JOB_FINISHED, split='train'),
                        lambda: ActivityDraft('run-1', ActivityKind.JOB_FINISHED, step=1)):
            with self.assertRaises(ValueError):
                invalid()
        for after, limit in ((-1, 1), (False, 1), (0, 0), (0, 1000)):
            with self.assertRaises(ValueError):
                self.archive.replay('run-1', after=after, limit=limit)

    def test_refuses_linked_storage_and_an_unrelated_database(self):
        for link_name in (ActivityArchive.DATABASE, f'{ActivityArchive.DATABASE}-wal'):
            storage = self.directory / f'storage-{link_name}'
            storage.mkdir()
            linked = storage / link_name
            linked.symlink_to(self.directory / ActivityArchive.DATABASE)
            with self.assertRaises(ArchiveError):
                ActivityArchive(storage)
        foreign = self.directory / 'foreign'
        foreign.mkdir()
        with sqlite3.connect(foreign / ActivityArchive.DATABASE) as db:
            db.execute('CREATE TABLE unrelated (value TEXT)')
        with self.assertRaises(ArchiveError):
            ActivityArchive(foreign)
        with sqlite3.connect(foreign / ActivityArchive.DATABASE) as db:
            self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [('unrelated',)])

    def test_concurrent_append_keeps_seq_and_dedup_consistent(self):
        def append(index):
            return self.archive.append(self.draft(job=f'job-{index}'), payload=b'shared data')

        with ThreadPoolExecutor(max_workers=4) as pool:
            events = list(pool.map(append, range(16)))
        self.assertEqual(sorted(event.sequence for event in events), list(range(1, 17)))
        self.assertEqual(self.archive.usage().blobs, 1)
        self.assertEqual([event.cursor for event in self.archive.replay('run-1')], list(range(1, 17)))


if __name__ == '__main__':
    unittest.main()
