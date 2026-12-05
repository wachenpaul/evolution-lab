"""Capture only agent files from a trusted supervisor's quiescent Linux workspace.

The caller holds the root directory descriptor and confirms that the candidate
and its child processes can no longer modify the workspace. The exporter
performs no mounts, process cleanup or candidate execution.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
import stat

from .snapshot import SnapshotError, _portable_agent_path
from .snapshot_archive import write_snapshot_archive


@dataclass(frozen=True, slots=True)
class ExportLimits:
    files: int = 1_000
    file_bytes: int = 1_048_576
    total_bytes: int = 16_777_216
    entries: int = 2_000

    def __post_init__(self):
        limits = ((self.files, 1_000), (self.file_bytes, 1_048_576),
                  (self.total_bytes, 16_777_216), (self.entries, 2_000))
        if any(type(value) is not int or not 1 <= value <= maximum for value, maximum in limits):
            raise SnapshotError('invalid workspace capture limits')


@contextmanager
def _owned_fd(descriptor: int):
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def _mount_id(descriptor: int) -> int:
    # Bind mounts can share a device number yet carry a different mount ID.
    with open(f'/proc/self/fdinfo/{descriptor}', 'rb') as metadata:
        for line in metadata:
            if line.startswith(b'mnt_id:'):
                value = line.partition(b':')[2].strip()
                if value.isdigit():
                    return int(value)
    raise SnapshotError('workspace mount identity is unavailable')


def _signature(info: os.stat_result) -> tuple:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _read_file(reference: int, info: os.stat_result) -> bytes:
    # Open only an already inspected regular file via its pinned Linux reference.
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK
    content = bytearray()
    with _owned_fd(os.open(f'/proc/self/fd/{reference}', flags)) as fd:
        if _signature(os.fstat(fd)) != _signature(info):
            raise SnapshotError('snapshot file changed before capture')
        while len(content) <= info.st_size:
            part = os.read(fd, min(65_536, info.st_size + 1 - len(content)))
            if not part:
                break
            content.extend(part)
        if len(content) != info.st_size or _signature(os.fstat(fd)) != _signature(info):
            raise SnapshotError('snapshot file changed during capture')
    return bytes(content)


def capture_workspace(workspace_fd: int, *, limits: ExportLimits = ExportLimits()) -> bytes:
    """Capture regular files from an explicit agent/ tree without resolving links."""
    if type(workspace_fd) is not int or workspace_fd < 0 or type(limits) is not ExportLimits or not hasattr(os, 'O_PATH'):
        raise SnapshotError('workspace export requires a trusted Linux directory descriptor and typed limits')
    reference_flags = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    files = []
    paths = set()
    entries = total = 0

    def walk(reference: int, relative: str, depth: int) -> None:
        nonlocal entries, total
        entries += 1
        if entries > limits.entries or depth > 24 or _mount_id(reference) != root_mount:
            raise SnapshotError('snapshot exceeds tree limits or crosses a mount boundary')
        folded = relative.casefold()
        if folded in paths:
            raise SnapshotError('snapshot has a case-insensitive path collision')
        paths.add(folded)
        initial = os.fstat(reference)
        if stat.S_ISDIR(initial.st_mode):
            _portable_agent_path(relative, file=False)
            with _owned_fd(os.open('.', directory_flags, dir_fd=reference)) as directory:
                with os.scandir(directory) as children:
                    for child in children:
                        with _owned_fd(os.open(child.name, reference_flags, dir_fd=directory)) as item:
                            walk(item, f'{relative}/{child.name}', depth + 1)
            if _signature(os.fstat(reference)) != _signature(initial):
                raise SnapshotError('snapshot directory changed during capture')
            return
        if relative == 'agent' or not stat.S_ISREG(initial.st_mode) or initial.st_nlink != 1:
            raise SnapshotError('snapshot accepts only single-link regular files below agent/')
        _portable_agent_path(relative)
        if len(files) >= limits.files or initial.st_size > min(limits.file_bytes, limits.total_bytes - total):
            raise SnapshotError('snapshot exceeds file or byte limits')
        files.append((relative, _read_file(reference, initial)))
        total += initial.st_size

    try:
        if not stat.S_ISDIR(os.fstat(workspace_fd).st_mode):
            raise SnapshotError('workspace descriptor must be a directory')
        root_mount = _mount_id(workspace_fd)
        with _owned_fd(os.open('agent', reference_flags, dir_fd=workspace_fd)) as root:
            walk(root, 'agent', 0)
        return write_snapshot_archive(tuple(files))
    except OSError:
        raise SnapshotError('workspace could not be captured safely') from None
