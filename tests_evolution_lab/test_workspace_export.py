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

    def test_symlinks_hardlinks_and_special_files_fail_closed(self):
        external = self.workspace / 'external.txt'
        external.write_bytes(b'private fixture marker\n')
        forbidden = self.agent / 'forbidden.txt'
        for operation in (lambda: forbidden.symlink_to(external), lambda: os.link(external, forbidden),
                          lambda: os.mkfifo(forbidden)):
            with self.subTest(operation=operation):
                operation()
                try:
                    with self.assertRaises(SnapshotError):
                        self.capture()
                finally:
                    forbidden.unlink()

    def test_root_symlink_protected_paths_and_oversized_exports_are_rejected(self):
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
        (self.agent / 'credentials').mkdir()
        with self.assertRaises(SnapshotError):
            self.capture()

    def test_mount_change_and_modified_content_are_rejected(self):
        path = self.agent / 'small.txt'
        path.write_bytes(b'12')
        with patch('evolution_lab.workspace_export._mount_id', side_effect=(1, 2)):
            with self.assertRaises(SnapshotError):
                self.capture()
        read = os.read

        def mutate_after_read(descriptor, buffer_size):
            result = read(descriptor, buffer_size)
            path.write_bytes(b'34')
            return result

        with patch('evolution_lab.workspace_export.os.read', side_effect=mutate_after_read):
            with self.assertRaises(SnapshotError):
                self.capture()

    def test_portable_identity_rejects_case_collisions_and_limits_directory_entries(self):
        (self.agent / 'unique.txt').write_bytes(b'')
        (self.agent / 'Library').mkdir()
        (self.agent / 'library').mkdir()
        with self.assertRaises(SnapshotError):
            self.capture()
        (self.agent / 'library').rmdir()
        with self.assertRaises(SnapshotError):
            self.capture(limits=ExportLimits(entries=2))


if __name__ == '__main__':
    unittest.main()
