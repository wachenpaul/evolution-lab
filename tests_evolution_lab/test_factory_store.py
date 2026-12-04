import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from evolution_lab.curriculum import BenchmarkDraft, FactoryDecision, FactoryState, FactoryValidation
from evolution_lab.factory_store import FactoryStore, FactoryStoreError


class FactoryStoreTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / 'factory.sqlite'
        self.factory = FactoryStore(self.path)
        self.draft = BenchmarkDraft('catalog', 1, 'draft-author', 'b' * 64)
        self.failed = FactoryValidation(self.draft.sha256, 'fixture-verifier', 'a' * 64, 'c' * 64,
                                        'd' * 64, True, 3, 2, True)
        self.passed = replace(self.failed, report_sha256='e' * 64, negatives_rejected=3)
        self.approve = FactoryDecision(self.draft.sha256, 'human-reviewer', 'e' * 64, True)

    def test_restart_reconstructs_quarantine_reports_and_approved_records(self):
        self.assertEqual(self.factory.snapshot().revision, 0)
        submitted = self.factory.submit(self.draft, expected_revision=0)
        self.assertEqual((submitted.revision, submitted.record.state), (1, FactoryState.QUARANTINED))
        self.factory.record_validation(self.failed, expected_revision=1)

        reopened = FactoryStore(self.path)
        after_failure = reopened.snapshot()
        self.assertEqual(after_failure, self.factory.snapshot())
        self.assertEqual(after_failure.revision, 2)
        self.assertEqual(after_failure.eligible, ())
        self.assertEqual(after_failure.records[0].validation_attempts, (self.failed,))

        validated = reopened.record_validation(self.passed, expected_revision=2)
        self.assertEqual(validated.record.state, FactoryState.VALIDATED)
        self.assertEqual(reopened.snapshot().eligible, ())
        approved = reopened.decide(self.approve, expected_revision=3)
        durable = FactoryStore(self.path).snapshot()
        self.assertEqual((durable.revision, durable.records, durable.eligible), (4, (approved.record,), (self.draft,)))
        self.assertEqual(durable.records[0].validation_attempts, (self.failed, self.passed))

    def test_exact_command_retry_returns_original_ack_after_later_operations(self):
        submitted = self.factory.submit(self.draft, expected_revision=0, command_id='submit-1')
        self.factory.record_validation(self.passed, expected_revision=1, command_id='verification')
        approved = self.factory.decide(self.approve, expected_revision=2, command_id='review')

        reopened = FactoryStore(self.path)
        self.assertEqual(reopened.submit(self.draft, expected_revision=0, command_id='submit-1'), submitted)
        self.assertEqual(reopened.decide(self.approve, expected_revision=2, command_id='review'), approved)
        self.assertEqual(reopened.snapshot().revision, 3)
        with self.assertRaisesRegex(FactoryStoreError, 'command ID conflict'):
            reopened.submit(self.draft, expected_revision=1, command_id='submit-1')
        with self.assertRaisesRegex(FactoryStoreError, 'command ID conflict'):
            reopened.decide(replace(self.approve, approved=False), expected_revision=2, command_id='review')

    def test_concurrent_compare_and_swap_has_one_winner(self):
        barrier = Barrier(2)
        factories = (self.factory, FactoryStore(self.path))
        drafts = (self.draft, replace(self.draft, version=2))

        def write(index):
            barrier.wait(timeout=2)
            try:
                return factories[index].submit(drafts[index], expected_revision=0)
            except FactoryStoreError as exc:
                return str(exc)

        with ThreadPoolExecutor(2) as pool:
            outcomes = tuple(pool.map(write, (0, 1)))
        self.assertEqual(sum(outcome == 'stale factory revision' for outcome in outcomes), 1)
        snapshot = self.factory.snapshot()
        self.assertEqual((snapshot.revision, len(snapshot.records)), (1, 1))
        missing = next(draft for draft in drafts if draft != snapshot.records[0].draft)
        self.factory.submit(missing, expected_revision=snapshot.revision)
        self.assertEqual(self.factory.snapshot().revision, 2)

    def test_failed_or_nonindependent_reviews_leave_no_operation(self):
        self.factory.submit(self.draft, expected_revision=0)
        with self.assertRaisesRegex(FactoryStoreError, 'validated evidence'):
            self.factory.decide(self.approve, expected_revision=1)
        with self.assertRaisesRegex(FactoryStoreError, 'independent validator'):
            self.factory.record_validation(replace(self.passed, validator=self.draft.author), expected_revision=1)
        self.factory.record_validation(self.passed, expected_revision=1)
        with self.assertRaisesRegex(FactoryStoreError, 'validated evidence'):
            self.factory.decide(replace(self.approve, report_sha256=self.failed.report_sha256), expected_revision=2)
        self.assertEqual(self.factory.snapshot().revision, 2)
        self.assertEqual(self.factory.snapshot().eligible, ())

    def test_store_rejects_wrong_database_and_schema_versions(self):
        foreign = self.directory / 'other.sqlite'
        with sqlite3.connect(foreign) as db:
            db.execute('CREATE TABLE unrelated (value TEXT)')
        with self.assertRaisesRegex(FactoryStoreError, 'database format'):
            FactoryStore(foreign)
        with sqlite3.connect(foreign) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT name FROM sqlite_schema WHERE type="table"').fetchall(), [('unrelated',)])
        with sqlite3.connect(self.path) as db:
            db.execute('PRAGMA user_version=9')
        with self.assertRaisesRegex(FactoryStoreError, 'database format'):
            FactoryStore(self.path)
        with self.assertRaises(FactoryStoreError):
            FactoryStore(':memory:')

    def test_malformed_persisted_history_fails_closed(self):
        for index, (statement, params) in enumerate((
            ('UPDATE factory_events SET payload = ? WHERE revision = 1', ('{}',)),
            ('UPDATE factory_events SET digest = ? WHERE revision = 1', ('0' * 64,)),
            ('DELETE FROM factory_events WHERE revision = 1', ()),
            ('UPDATE factory_head SET revision = 0 WHERE id = 1', ()),
        )):
            with self.subTest(statement=statement):
                path = self.directory / f'corrupt-{index}.sqlite'
                store = FactoryStore(path)
                store.submit(self.draft, expected_revision=0)
                with sqlite3.connect(path) as db:
                    db.execute(statement, params)
                with self.assertRaisesRegex(FactoryStoreError, 'invalid persisted factory history'):
                    FactoryStore(path)
                with self.assertRaisesRegex(FactoryStoreError, 'invalid persisted factory history'):
                    store.snapshot()

    def test_store_rejects_invalid_revision_command_and_untyped_operations(self):
        for revision in (-1, True, 0.0):
            with self.subTest(revision=revision), self.assertRaises(FactoryStoreError):
                self.factory.submit(self.draft, expected_revision=revision)
        for identifier in ('', ' ', 'x' * 161, 'multiline\ncommand'):
            with self.subTest(identifier=identifier), self.assertRaises(FactoryStoreError):
                self.factory.submit(self.draft, expected_revision=0, command_id=identifier)
        with self.assertRaises(FactoryStoreError):
            self.factory.submit({'family': 'catalog'}, expected_revision=0)
        self.assertEqual(self.factory.snapshot().revision, 0)


if __name__ == '__main__':
    unittest.main()
