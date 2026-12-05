from contextlib import closing, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from evolution_lab.__main__ import main
from evolution_lab.archive import ActivityArchive, ActivityDraft, ActivityKind
from evolution_lab.backup import BackupError, create_backup
from evolution_lab.evaluation import Split


class ActivityBackupTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / 'archive'
        self.directory.mkdir()
        self.archive = ActivityArchive(self.directory)
        self.archive.append(ActivityDraft('run', ActivityKind.JOB_FINISHED, job_id='public', split=Split.TRAIN),
                            payload=b'synthetic approved evidence')
        self.archive.approve_training('run', 'public')
        self.archive.append(ActivityDraft('run', ActivityKind.JOB_FINISHED, job_id='private', split=Split.LOCKED_HOLDOUT),
                            payload=b'synthetic protected evidence')

    def test_backup_copies_committed_wal_and_preserves_training_projection_after_restore(self):
        path = self.directory / ActivityArchive.DATABASE
        keeper = sqlite3.connect(path)
        self.addCleanup(keeper.close)
        keeper.execute('SELECT 1 FROM activities').fetchone()
        self.archive.append(ActivityDraft('run', ActivityKind.RUN_STOPPED))
        backup = self.root / 'backup.sqlite'
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(['backup', '--activity-dir', str(self.directory), '--output', str(backup)]), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result['activity_schema_version'], 3)
        with redirect_stdout(StringIO()):
            self.assertEqual(main(['verify-backup', str(backup), '--sha256', result['sha256'], '--activity']), 0)
            target = self.root / 'restored'
            target.mkdir()
            self.assertEqual(main(['restore', str(backup), '--sha256', result['sha256'], '--activity',
                                   '--output', str(target / ActivityArchive.DATABASE)]), 0)
        restored = ActivityArchive(target)
        self.assertEqual(restored.usage().events, 3)
        self.assertEqual(restored.replay_training('run'), self.archive.replay_training('run'))
        self.assertNotIn('private', str(restored.replay('run')))

    def test_backup_detects_a_corrupt_content_digest(self):
        source = self.directory / ActivityArchive.DATABASE
        with closing(sqlite3.connect(source)) as connection, connection:
            connection.execute('UPDATE blobs SET body = zeroblob(size)')
        output = self.root / 'must-not-exist.sqlite'
        with self.assertRaises(BackupError):
            create_backup(source, output, activity=True)
        self.assertFalse(output.exists())

    def test_backup_rejects_protected_activity_inserted_into_a_training_publication(self):
        source = self.directory / ActivityArchive.DATABASE
        with closing(sqlite3.connect(source)) as connection, connection:
            connection.execute('''INSERT INTO training_publications
                SELECT run_id, 2, sequence FROM activities WHERE split=?''', (Split.LOCKED_HOLDOUT.value,))
        with self.assertRaisesRegex(BackupError, 'training provenance'):
            create_backup(source, self.root / 'rejected.sqlite', activity=True)


if __name__ == '__main__':
    unittest.main()
