import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from evolution_lab.__main__ import main
from evolution_lab.archive import ActivityArchive, ActivityKind
from evolution_lab.control import ControlLedger


class CLITests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / 'control.db'
        self.ledger = ControlLedger(self.path)
        self.ledger.create('fixture', manifest={'private': 'private-marker'},
                           token_limit=20, step_limit=5, max_jobs=1, wall_seconds=60)

    def invoke(self, *args):
        output = io.StringIO()
        errors = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = main(list(args))
        return code, output.getvalue(), errors.getvalue()

    def test_status_omits_private_manifest(self):
        code, output, _ = self.invoke('status', '--db', str(self.path), 'fixture')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)['state'], 'DRAFT')
        self.assertNotIn('private-marker', output)

    def test_stop_requires_confirmation_and_retains_cleanup_gate(self):
        ready = self.ledger.preflight('fixture', expected_revision=0, report_ref='fixture', passed=True)
        self.ledger.command('fixture', command_id='fixture-start', actor='fixture',
                            action='start', expected_revision=ready['revision'], reason='trusted fixture')
        self.ledger.reserve('fixture', 'active', tokens=1, steps=1, wall_seconds=10)
        code, _, _ = self.invoke('stop', '--db', str(self.path), 'fixture')
        self.assertEqual(code, 2)
        code, output, _ = self.invoke('stop', '--db', str(self.path), 'fixture', '--confirm')
        self.assertEqual(code, 0)
        state = json.loads(output)
        self.assertEqual(state['state'], 'STOPPING')
        self.assertEqual(state['active_or_unknown_jobs'], 1)

    def test_status_rejects_missing_database_without_creating_one(self):
        missing = self.path.with_name('missing.db')
        self.assertEqual(self.invoke('status', '--db', str(missing), 'fixture')[0], 2)
        self.assertFalse(missing.exists())

    def test_fixture_check_runs_only_independently_verified_synthetic_cases(self):
        code, output, _ = self.invoke('check-fixtures')
        self.assertEqual(code, 0)
        result = json.loads(output)
        self.assertEqual(result['valid'], result['cases'])
        self.assertEqual(result['cases'], 45)
        self.assertEqual(result['mode'], 'synthetic-fixtures')
        self.assertNotIn('gpu', result)

    def test_explicit_run_persists_fixture_results_and_operator_history(self):
        archive_dir = self.path.parent / 'activity'
        archive_dir.mkdir()
        args = ('run-fixtures', '--db', str(self.path), '--archive-dir', str(archive_dir), 'reference-fixtures')
        self.assertEqual(self.invoke(*args)[0], 2)
        with self.assertRaisesRegex(ValueError, 'unknown run'):
            self.ledger.view('reference-fixtures')
        code, output, _ = self.invoke(*args, '--confirm')
        self.assertEqual(code, 0)
        result = json.loads(output)
        self.assertEqual((result['state'], result['valid'], result['cases']), ('COMPLETED', 45, 45))
        ledger = ControlLedger(self.path)
        self.assertEqual(len(ledger.jobs('reference-fixtures')), 45)
        archive = ActivityArchive(archive_dir)
        events = archive.replay('reference-fixtures')
        self.assertEqual(events[0].kind, ActivityKind.RUN_STARTED)
        self.assertEqual(events[-1].kind, ActivityKind.RUN_STOPPED)
        self.assertEqual(sum(event.kind is ActivityKind.JOB_FINISHED for event in events), 45)
        self.assertEqual(archive.replay_training('reference-fixtures'), ())
        self.assertEqual(self.invoke(*args, '--confirm')[0], 2)

    def test_backup_verify_and_restore_operator_entry_points(self):
        backup = self.path.with_name('backup.db')
        restored = self.path.with_name('restored.db')
        code, output, _ = self.invoke('backup', '--db', str(self.path), '--output', str(backup))
        self.assertEqual(code, 0)
        digest = json.loads(output)['sha256']
        self.assertEqual(self.invoke('verify-backup', str(backup), '--sha256', digest)[0], 0)
        self.assertEqual(self.invoke('restore', str(backup), '--sha256', digest, '--output', str(restored))[0], 0)
        self.assertEqual(ControlLedger(restored).view('fixture')['state'], 'DRAFT')
        self.assertEqual(self.invoke('restore', str(backup), '--sha256', digest, '--output', str(restored))[0], 2)


if __name__ == '__main__':
    unittest.main()
