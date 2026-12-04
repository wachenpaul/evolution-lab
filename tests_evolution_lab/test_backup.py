import hashlib
import os
import sqlite3
import stat
import tempfile
import unittest
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from evolution_lab.backup import BackupError, create_backup, restore_backup, verify_backup
from evolution_lab.control import ControlLedger


class BackupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'live.sqlite'
        self.backup = self.root / 'backup.sqlite'
        self.restored = self.root / 'restored.sqlite'

    def create_run(self, *, start=False):
        ledger = ControlLedger(self.source, clock=lambda: 100)
        ledger.create('r1', manifest={'fixture': 'local-only-entry'}, token_limit=20,
                      step_limit=5, max_jobs=2, wall_seconds=60)
        if start:
            ledger.preflight('r1', expected_revision=0, report_ref='fixture-check', passed=True)
            ledger.command('r1', command_id='cmd', actor='operator', action='start',
                           expected_revision=1, reason='fixture')
            ledger.reserve('r1', 'job', tokens=10, steps=2, wall_seconds=20)
        return ledger

    def test_backup_captures_committed_wal_and_fresh_restore_is_verified(self):
        ControlLedger(self.source, clock=lambda: 100)
        with closing(sqlite3.connect(self.source)) as writer:
            self.assertEqual(writer.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
            writer.execute('PRAGMA wal_autocheckpoint=0')
            self.assertEqual(writer.execute('SELECT COUNT(*) FROM runs').fetchone()[0], 0)
            ledger = self.create_run(start=True)
            expected_events = ledger.events('r1')
            self.assertTrue(Path(str(self.source) + '-wal').exists())
            writer.execute('BEGIN IMMEDIATE')
            writer.execute("UPDATE runs SET revision=900 WHERE id='r1'")
            manifest = create_backup(self.source, self.backup)
            writer.rollback()

        self.assertEqual(manifest.schema_version, 1)
        self.assertEqual(manifest.ledger_schema_version, 3)
        self.assertEqual(manifest.sha256, hashlib.sha256(self.backup.read_bytes()).hexdigest())
        self.assertEqual(manifest.size_bytes, self.backup.stat().st_size)
        self.assertNotIn('local-only-entry', str(asdict(manifest)))
        self.assertNotIn(str(self.source), str(asdict(manifest)))
        if os.name == 'posix':
            self.assertEqual(stat.S_IMODE(self.backup.stat().st_mode), 0o600)
        self.assertEqual(verify_backup(self.backup, expected_sha256=manifest.sha256), manifest)
        self.assertEqual(restore_backup(self.backup, self.restored, expected_sha256=manifest.sha256), manifest)
        self.assertEqual(self.backup.read_bytes(), self.restored.read_bytes())
        for suffix in ('-wal', '-shm', '-journal'):
            self.assertFalse(Path(str(self.backup) + suffix).exists())

        restored_ledger = ControlLedger(self.restored, clock=lambda: 100)
        self.assertEqual(restored_ledger.events('r1'), expected_events)
        self.assertEqual(restored_ledger.view('r1')['revision'], ledger.view('r1')['revision'])
        interrupted = restored_ledger.recover_after_crash('r1')
        self.assertEqual(interrupted['state'], 'RECOVERY_REQUIRED')
        self.assertEqual(interrupted['tokens_reserved'], 10)
        self.assertEqual(restored_ledger.jobs('r1')[0]['status'], 'UNKNOWN')

    def test_earlier_ledger_versions_can_be_backed_up_and_migrated(self):
        for version in (1, 2):
            with self.subTest(version=version):
                self.create_run()
                with closing(sqlite3.connect(self.source)) as connection, connection:
                    connection.execute('ALTER TABLE runs DROP COLUMN scheduler_slots')
                    if version == 1:
                        connection.execute('DROP TABLE clock_guard')
                    connection.execute(f'PRAGMA user_version={version}')
                manifest = create_backup(self.source, self.backup)
                self.assertEqual(manifest.ledger_schema_version, version)
                restore_backup(self.backup, self.restored, expected_sha256=manifest.sha256)
                self.assertEqual(ControlLedger(self.restored, clock=lambda: 100).view('r1')['state'], 'DRAFT')
                upgraded_copy = self.root / 'upgraded.sqlite'
                self.assertEqual(create_backup(self.restored, upgraded_copy).ledger_schema_version, 3)
                for path in (self.source, self.backup, self.restored, upgraded_copy):
                    path.unlink()

    def test_existing_targets_and_stale_sidecars_are_preserved(self):
        self.create_run()
        manifest = create_backup(self.source, self.backup)
        self.restored.write_bytes(b'existing destination')
        with self.assertRaises(BackupError):
            restore_backup(self.backup, self.restored, expected_sha256=manifest.sha256)
        self.assertEqual(self.restored.read_bytes(), b'existing destination')
        with self.assertRaises(BackupError):
            create_backup(self.source, self.backup)
        self.assertEqual(verify_backup(self.backup, expected_sha256=manifest.sha256), manifest)

        another_target = self.root / 'isolated.sqlite'
        sidecar = Path(str(another_target) + '-wal')
        sidecar.write_bytes(b'stale data')
        with self.assertRaises(BackupError):
            restore_backup(self.backup, another_target, expected_sha256=manifest.sha256)
        self.assertFalse(another_target.exists())
        self.assertEqual(sidecar.read_bytes(), b'stale data')

    def test_destination_created_at_publication_is_never_overwritten(self):
        self.create_run()
        link = os.link

        def publish_after_competitor(source, destination):
            Path(destination).write_bytes(b'other writer')
            link(source, destination)

        with patch('evolution_lab.backup.os.link', side_effect=publish_after_competitor):
            with self.assertRaises(BackupError):
                create_backup(self.source, self.backup)
        self.assertEqual(self.backup.read_bytes(), b'other writer')
        self.assertEqual(set(self.root.iterdir()), {self.source, self.backup})

    def test_wrong_digest_corruption_and_source_sidecars_block_restore(self):
        self.create_run()
        manifest = create_backup(self.source, self.backup)
        for digest in ('0' * 64, 'invalid'):
            with self.subTest(digest=digest), self.assertRaises(BackupError):
                restore_backup(self.backup, self.restored, expected_sha256=digest)
            self.assertFalse(self.restored.exists())
        with self.assertRaises(BackupError):
            verify_backup(self.backup, expected_sha256='0' * 64)
        sidecar = Path(str(self.backup) + '-journal')
        sidecar.write_bytes(b'stale data')
        with self.assertRaises(BackupError):
            verify_backup(self.backup, expected_sha256=manifest.sha256)
        sidecar.unlink()
        corrupt = bytearray(self.backup.read_bytes())
        corrupt[:16] = b'invalid db file!'
        self.backup.write_bytes(corrupt)
        with self.assertRaises(BackupError):
            restore_backup(self.backup, self.restored, expected_sha256=hashlib.sha256(corrupt).hexdigest())
        self.assertFalse(self.restored.exists())

    def test_integrity_checks_expected_schema_and_missing_foreign_rows(self):
        self.create_run()
        for sql in ('CREATE TABLE extra (value TEXT)', 'PRAGMA user_version=123',
                    'DELETE FROM clock_guard', 'DELETE FROM runs'):
            with self.subTest(sql=sql), closing(sqlite3.connect(self.source)) as connection:
                temporary = self.root / 'source-fragment.sqlite'
                with closing(sqlite3.connect(temporary)) as copy:
                    connection.backup(copy)
                    copy.execute(sql)
                    copy.commit()
                with self.assertRaises(BackupError):
                    create_backup(temporary, self.backup)
                digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
                with self.assertRaises(BackupError):
                    restore_backup(temporary, self.restored, expected_sha256=digest)
                self.assertFalse(self.backup.exists())
                self.assertFalse(self.restored.exists())
                temporary.unlink()

    def test_missing_and_over_limit_inputs_do_not_create_output(self):
        with self.assertRaises(BackupError):
            create_backup(self.source, self.backup)
        self.create_run()
        with patch('evolution_lab.backup.MAX_BACKUP_BYTES', 100):
            with self.assertRaises(BackupError):
                create_backup(self.source, self.backup)
        self.assertFalse(self.backup.exists())
