from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import platform
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evolution_lab.__main__ import main
from evolution_lab.archive import ActivityArchive
from evolution_lab.control import ControlLedger
from evolution_lab.run_manifest import AdmissionBudget, RunManifest
from evolution_lab.sandbox import PinnedSandboxImage
from evolution_lab.snapshot_archive import read_snapshot_archive
from evolution_lab.snapshot_fixture_image import CANDIDATE_SHA256, reference_job
from test_sandbox import IMAGE_ID
from test_sandbox_lifecycle import FixtureBackend


class SnapshotFixtureImageTests(unittest.TestCase):
    @unittest.skipUnless(platform.system() == 'Linux' and platform.machine() == 'x86_64'
                         and Path('/usr/bin/cc').is_file(), 'requires the Linux amd64 fixture compiler')
    def test_build_context_is_reproducible_and_worker_exports_only_approved_input(self):
        image = PinnedSandboxImage('sha256:' + '1' * 64)
        job = reference_job()
        with TemporaryDirectory() as work, redirect_stdout(StringIO()) as output:
            path = Path(work)
            manifests = []
            for name in ('first', 'second'):
                context = path / name
                self.assertEqual(main(['prepare-snapshot-image', '--context', str(context)]), 0)
                self.assertEqual(sorted(file.name for file in context.iterdir()), ['Dockerfile', 'evolution-lab-fixture'])
                manifests.append(json.loads(output.getvalue().splitlines()[-1]))
            self.assertEqual(manifests[0], manifests[1])
            self.assertEqual(main(['snapshot-fixture-spec', '--image-id', image.image_id]), 0)
            spec = json.loads(output.getvalue().splitlines()[-1])
            self.assertEqual(spec['benchmark_suite_sha256'], job.fingerprint(image))
            command = (str(path / 'first' / 'evolution-lab-fixture'), 'fixture-v1')
            workspace = path / 'workspace'
            workspace.mkdir()
            result = subprocess.run(command, input=job.request.stdin, cwd=workspace, capture_output=True, timeout=2)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stderr, b'')
            snapshot = read_snapshot_archive(result.stdout)
            self.assertEqual(snapshot.identity.sha256, spec['candidate_sha256'])
            self.assertEqual(snapshot.files, (('agent/fixture.txt', b'Fixed Evolution Lab fixture.\n'),))
            self.assertEqual((workspace / 'agent' / 'fixture.txt').read_bytes(), snapshot.files[0][1])
            for inputs in (b'', job.request.stdin + b'extra', job.request.stdin.replace(b'{}', b'{"path":"/tmp"}')):
                with self.subTest(inputs=inputs):
                    rejected = subprocess.run(command, input=inputs, cwd=workspace, capture_output=True, timeout=2)
                    self.assertNotEqual(rejected.returncode, 0)
                    self.assertEqual(rejected.stdout, b'')
            collision = path / 'collision'
            collision.mkdir()
            (collision / 'agent').symlink_to(workspace / 'agent', target_is_directory=True)
            rejected = subprocess.run(command, input=job.request.stdin, cwd=collision, capture_output=True, timeout=2)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(rejected.stdout, b'')

    def test_docker_entry_point_requires_an_explicit_confirmation(self):
        with TemporaryDirectory() as work, redirect_stderr(StringIO()) as error:
            db = Path(work) / 'must-not-be-created.db'
            status = main(['execute-snapshot-fixture', '--db', str(db), '--run', 'one',
                           '--image-id', 'sha256:' + '1' * 64, '--docker-config', work])
            self.assertEqual(status, 2)
            self.assertIn('--confirm-fixture', error.getvalue())
            self.assertFalse(db.exists())

    def test_explicit_run_checks_image_plan_and_finalizes_after_verified_cleanup(self):
        with TemporaryDirectory() as work, redirect_stderr(StringIO()), redirect_stdout(StringIO()) as output:
            path = Path(work)
            db = path / 'control.db'
            ledger = ControlLedger(db)
            view = ledger.create('fixture', manifest=RunManifest('1' * 40, CANDIDATE_SHA256, '2' * 64, '3' * 64,
                                 reference_job().fingerprint(PinnedSandboxImage(IMAGE_ID)), '4' * 64, '5' * 64, 0,
                                 AdmissionBudget(1, 1, 1, 30)), token_limit=1, step_limit=1, max_jobs=1, wall_seconds=30)
            view = ledger.preflight('fixture', expected_revision=view['revision'], report_ref='6' * 64, passed=True)
            ledger.command('fixture', command_id='start', actor='reviewer', action='start',
                           expected_revision=view['revision'], reason='Trusted fixture approval')
            argv = ['execute-snapshot-fixture', '--db', str(db), '--run', 'fixture', '--docker-config', work,
                    '--archive-dir', work, '--confirm-fixture', '--image-id']
            backend = FixtureBackend()
            archive = BytesIO()
            with tarfile.open(fileobj=archive, mode='w', format=tarfile.USTAR_FORMAT) as writer:
                body = b'Fixed Evolution Lab fixture.\n'
                entry = tarfile.TarInfo('agent/fixture.txt')
                entry.size = len(body)
                writer.addfile(entry, BytesIO(body))
            backend.output = archive.getvalue()
            with patch('evolution_lab.docker_backend.LocalDockerBackend', return_value=backend) as fake:
                self.assertEqual(main(argv + ['sha256:' + '7' * 64]), 2)
                fake.assert_not_called()
                self.assertEqual(main(argv + [IMAGE_ID]), 0)
            self.assertEqual(json.loads(output.getvalue())['state'], 'COMPLETED')
            self.assertEqual(ledger.jobs('fixture')[0]['status'], 'COMPLETED')
            self.assertEqual(ActivityArchive(path).artifacts('fixture')[0].snapshot_sha256, CANDIDATE_SHA256)


if __name__ == '__main__':
    unittest.main()
