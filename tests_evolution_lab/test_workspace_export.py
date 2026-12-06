from contextlib import contextmanager
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evolution_lab.snapshot import SnapshotError, identify
from evolution_lab.snapshot_archive import read_snapshot_archive
from evolution_lab.workspace_export import ExportLimits, capture_workspace


@unittest.skipUnless(hasattr(os, 'O_PATH'), 'workspace export requires Linux')
class WorkspaceExportTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workspace = Path(directory.name)
        self.agent = self.workspace / 'agent'
        self.agent.mkdir()

    @contextmanager
    def workspace_fd(self):
        descriptor = os.open(self.workspace, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            yield descriptor
        finally:
            os.close(descriptor)

    def capture(self, **args):
        with self.workspace_fd() as workspace:
            return capture_workspace(workspace, **args)

    def test_exact_export_is_deterministic_and_leaves_siblings_outside_the_snapshot(self):
        (self.agent / 'lib').mkdir()
        (self.agent / 'config.txt').write_bytes(b'configuration\n')
        (self.agent / 'lib' / 'source.py').write_bytes(b'# ordinary synthetic source\n')
        (self.workspace / 'private.txt').write_bytes(b'private fixture marker\n')
        first = self.capture()
        second = self.capture()
        self.assertEqual(second, first)
        snapshot = read_snapshot_archive(first)
        expected = (('agent/config.txt', b'configuration\n'), ('agent/lib/source.py', b'# ordinary synthetic source\n'))
        self.assertEqual(snapshot.files, expected)
        self.assertEqual(snapshot.identity, identify(expected))
        self.assertNotIn(b'private fixture marker', first)

    def test_a_task_tree_round_trips_under_its_own_top_directory(self):
        task = self.workspace / 'task'
        (task / 'src').mkdir(parents=True)
        (task / 'src' / 'engine.py').write_bytes(b'# synthetic task source\n')
        (task / 'run.sh').write_bytes(b'#!/bin/sh\n')
        (task / 'run.sh').chmod(0o755)
        (self.agent / 'config.txt').write_bytes(b'agent file stays outside\n')
        snapshot = read_snapshot_archive(self.capture(top='task'), top='task')
        self.assertEqual(snapshot.files, (('task/run.sh', b'#!/bin/sh\n'),
                                          ('task/src/engine.py', b'# synthetic task source\n')))
        self.assertEqual(snapshot.executable, frozenset({'task/run.sh'}))
        with self.assertRaises(SnapshotError):
            read_snapshot_archive(self.capture(top='task'))  # an agent reader rejects a task tree

    def test_links_are_kept_as_text_hardlinks_as_files_and_special_files_skipped(self):
        external = self.workspace / 'external.txt'
        external.write_bytes(b'private fixture marker\n')
        (self.agent / 'link').symlink_to(external)
        os.link(external, self.agent / 'hard.txt')
        os.mkfifo(self.agent / 'pipe')
        (self.agent / 'run.sh').write_bytes(b'#!/bin/sh\n')
        (self.agent / 'run.sh').chmod(0o755)
        (self.agent / '.env').write_bytes(b'x')
        skipped = []
        snapshot = read_snapshot_archive(self.capture(skipped=skipped))
        self.assertEqual(snapshot.links, (('agent/link', str(external)),))
        self.assertEqual(dict(snapshot.files)['agent/hard.txt'], b'private fixture marker\n')
        self.assertEqual(snapshot.executable, frozenset({'agent/run.sh'}))
        self.assertIn('agent/.env', dict(snapshot.files))
        self.assertEqual(skipped, ['agent/pipe: special file'])

    def test_root_symlink_and_oversized_exports_are_rejected(self):
        actual = self.workspace / 'real'
        self.agent.rename(actual)
        self.agent.symlink_to(actual)
        with self.assertRaises(SnapshotError):
            self.capture()
        self.agent.unlink()
        actual.rename(self.agent)
        path = self.agent / 'small.txt'
        path.write_bytes(b'12')
        with self.assertRaises(SnapshotError):
            self.capture(limits=ExportLimits(file_bytes=1))

    def test_mount_change_and_modified_content_are_rejected(self):
        path = self.agent / 'small.txt'
        path.write_bytes(b'12')
        with patch('evolution_lab.workspace_export._mount_id', side_effect=(1, 2)):
            with self.assertRaises(SnapshotError):
                self.capture()
        read = os.read

        def mutate_after_read(descriptor, buffer_size):
            result = read(descriptor, buffer_size)
            # A different size: a same-size rewrite within one coarse kernel timestamp tick leaves the
            # metadata unchanged, and the capture detects changes through metadata only.
            path.write_bytes(b'345')
            return result

        with patch('evolution_lab.workspace_export.os.read', side_effect=mutate_after_read):
            with self.assertRaises(SnapshotError):
                self.capture()

    def test_case_variants_are_kept_and_directory_entries_can_be_limited(self):
        (self.agent / 'Library').mkdir()
        (self.agent / 'library').mkdir()
        (self.agent / 'Library' / 'a').write_bytes(b'1')
        (self.agent / 'library' / 'a').write_bytes(b'2')
        self.assertEqual(len(read_snapshot_archive(self.capture()).files), 2)
        with self.assertRaises(SnapshotError):
            self.capture(limits=ExportLimits(entries=2))

if __name__ == '__main__':
    unittest.main()
