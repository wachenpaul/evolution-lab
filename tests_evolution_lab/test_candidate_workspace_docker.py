"""Opt-in candidate workspace checks with a real local Docker daemon.

The test mounts a dedicated 32 MiB tmpfs as the workspace root, so it needs
root privileges in addition to the Docker release check opt-in.
"""

from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest

from evolution_lab.__main__ import main
from evolution_lab.archive import ActivityArchive
from evolution_lab.candidate_job import CandidateOutcome, execute_candidate_job
from evolution_lab.candidate_workspace import WorkspaceRoot
from evolution_lab.control import ControlLedger
from evolution_lab.docker_backend import LocalDockerBackend
from evolution_lab.workspace_fixture_image import CHILD_SHA256, PARENT_SHA256, prepare_image_context, reference_batch, reference_job
import test_docker_reference_integration as reference


class SlowRemoval(LocalDockerBackend):
    """Delay removal after a verified exit, beyond the fixture straggler's write."""

    def remove(self, identifier, *, deadline):
        time.sleep(2.5)
        super().remove(identifier, deadline=time.monotonic() + 5)


@unittest.skipUnless(os.environ.get('EVOLUTION_LAB_CHECK_DOCKER') == '1' and os.geteuid() == 0,
                     'opt-in to local Docker reference fixtures as root (dedicated tmpfs workspace)')
class CandidateWorkspaceDockerTests(unittest.TestCase):
    setUp = reference.DockerReferenceIntegrationTests.setUp
    build = reference.DockerReferenceIntegrationTests.build
    approved_run = reference.DockerReferenceIntegrationTests.approved_run

    def mount_workspace_root(self):
        root = self.work / 'workspaces'
        root.mkdir(mode=0o700)
        subprocess.run(('mount', '-t', 'tmpfs', '-o', 'size=32m,noexec,nosuid,nodev,mode=0700', 'tmpfs', str(root)),
                       check=True)
        self.addCleanup(subprocess.run, ('umount', str(root)), check=True)
        workspaces = WorkspaceRoot(root, max_filesystem_bytes=32 * 1024 * 1024)
        self.addCleanup(workspaces.close)
        return workspaces

    def complete(self, run_id):
        run = self.ledger.view(run_id)
        self.ledger.command(run_id, action='complete', command_id='complete', actor='test', confirmed=True,
                            reason='Plan finished', expected_revision=run['revision'])

    def test_operator_batch_captures_children_from_parallel_workers(self):
        image = self.build('workspace', prepare_image_context)
        workspaces = self.mount_workspace_root()
        batch = reference_batch()
        self.approved_run('workspace-batch', image, batch, PARENT_SHA256, len(batch.jobs))
        with redirect_stdout(StringIO()) as output:
            status = main(['execute-workspace-batch', '--db', str(self.db), '--run', 'workspace-batch',
                           '--image-id', image.image_id, '--docker-bin', str(self.docker), '--docker-config',
                           str(self.config), '--archive-dir', str(self.archive_path), '--workspace-root',
                           workspaces.path, '--workspace-max-bytes', str(32 * 1024 * 1024), '--confirm-fixture'])
        self.assertEqual(status, 0, output.getvalue())
        report = json.loads(output.getvalue())
        self.assertEqual(report['state'], 'COMPLETED')
        self.assertEqual(report['jobs'], [
            {'id': 'workspace-edit-1', 'outcome': 'captured', 'child_sha256': CHILD_SHA256},
            {'id': 'workspace-edit-2', 'outcome': 'captured', 'child_sha256': CHILD_SHA256},
            {'id': 'workspace-unchanged', 'outcome': 'unchanged', 'child_sha256': PARENT_SHA256}])
        snapshots = [item for item in self.archive.artifacts('workspace-batch') if item.info.name == 'candidate.tar']
        self.assertEqual({item.snapshot_sha256 for item in snapshots}, {CHILD_SHA256})
        self.assertEqual(os.listdir(workspaces.path), [])

    def test_container_exit_ends_stragglers_and_links_are_rejected(self):
        image = self.build('workspace', prepare_image_context)
        workspaces = self.mount_workspace_root()
        slow = SlowRemoval(self.docker, self.config)
        for mode, backend, expected in (('edit', slow, CandidateOutcome.CAPTURED),
                                        ('symlink', self.backend, CandidateOutcome.INVALID_WORKSPACE),
                                        ('fail', self.backend, CandidateOutcome.WORKER_FAILED)):
            with self.subTest(mode=mode):
                job = reference_job(mode)
                manifest, approval = self.approved_run(mode, image, job, PARENT_SHA256, 1)
                result = execute_candidate_job(self.ledger, mode, manifest, job, approval, backend, workspaces,
                                               archive=self.archive)
                self.complete(mode)
                self.assertEqual(result.outcome, expected)
                self.assertTrue(result.workspace_removed)
                if mode == 'edit':
                    # The straggler would have written agent/late.txt two seconds after the worker exited.
                    self.assertEqual(result.child.identity.sha256, CHILD_SHA256)
        self.assertEqual(os.listdir(workspaces.path), [])


if __name__ == '__main__':
    unittest.main()
