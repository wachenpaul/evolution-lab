"""Supervisor-owned host workspaces for candidate workers.

Each job gets a fresh directory below an operator-provided workspace root. The
directory is seeded with the parent's ``agent/`` files and bind-mounted as the
worker's ``/work``. A bind mount has no size limit of its own, so the root must
be a dedicated, size-bounded filesystem mounted ``noexec,nosuid,nodev``. The
supervisor re-checks this before every job.

The supervisor captures ``agent/`` only after Docker has confirmed the worker's
exit and container removal, so no worker process can still modify the files.
All directory operations use pinned descriptors and never follow links.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import re
import stat
from pathlib import Path
from threading import Lock
from typing import Callable

from .sandbox import WorkspaceMount
from .snapshot import SnapshotError, identify
from .workspace_export import ExportLimits, capture_workspace


REQUIRED_FLAGS = os.ST_NOEXEC | os.ST_NOSUID | os.ST_NODEV
WORKER_USER_AS_ROOT = (10001, 10001)
_JOB_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


class WorkspaceError(ValueError):
    """The workspace root or a job workspace cannot be used safely."""


@dataclass(frozen=True, slots=True)
class FilesystemEvidence:
    """What the supervisor observed about the workspace root before a job."""

    total_bytes: int
    flags: int


@dataclass(slots=True)
class PreparedWorkspace:
    job_id: str
    mount: WorkspaceMount
    parent_sha256: str
    _fd: int | None = field(default=None, repr=False)

    @property
    def descriptor(self) -> int:
        if self._fd is None:
            raise WorkspaceError('workspace descriptor is closed')
        return self._fd

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


def _fstatvfs(fd: int) -> FilesystemEvidence:
    info = os.fstatvfs(fd)
    return FilesystemEvidence(info.f_frsize * info.f_blocks, info.f_flag)


def _remove_entries(directory: int) -> None:
    # Owner or root can always regain write and search access to remove a tree.
    os.chmod(directory, 0o700)
    for entry in os.listdir(directory):
        info = os.stat(entry, dir_fd=directory, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            child = os.open(entry, _DIRECTORY, dir_fd=directory)
            try:
                _remove_entries(child)
            finally:
                os.close(child)
            os.rmdir(entry, dir_fd=directory)
        else:
            os.unlink(entry, dir_fd=directory)


class WorkspaceRoot:
    """A verified, private directory on a dedicated noexec, nosuid, nodev filesystem."""

    def __init__(self, path: str | Path, *, max_filesystem_bytes: int | None = None,
                 limits: ExportLimits = ExportLimits(),
                 filesystem: Callable[[int], FilesystemEvidence] = _fstatvfs):
        if ((max_filesystem_bytes is not None and (type(max_filesystem_bytes) is not int or max_filesystem_bytes < 1))
                or type(limits) is not ExportLimits or not callable(filesystem)):
            raise WorkspaceError('invalid workspace root settings')
        if not hasattr(os, 'O_PATH'):
            raise WorkspaceError('candidate workspaces require Linux or WSL2')
        text = os.fspath(path)
        if (type(text) is not str or not os.path.isabs(text) or os.path.realpath(text) != text
                or os.path.normpath(text) != text):
            raise WorkspaceError('workspace root must be a canonical absolute path without links')
        euid = os.geteuid()
        if euid == 0:
            self._owner = WORKER_USER_AS_ROOT
        else:
            self._owner = (os.getuid(), os.getgid())
            if 0 in self._owner:
                raise WorkspaceError('candidate workers must not share a root identity')
        self.path = text
        self._limits = limits
        self._max_bytes = max_filesystem_bytes
        self._filesystem = filesystem
        self._euid = euid
        self._lock = Lock()
        try:
            self._fd = os.open(text, _DIRECTORY)
        except OSError:
            raise WorkspaceError('workspace root is unavailable') from None
        try:
            self.verify()
        except BaseException:
            os.close(self._fd)
            raise

    @property
    def worker_user(self) -> str:
        return f'{self._owner[0]}:{self._owner[1]}'

    @property
    def limits(self) -> ExportLimits:
        return self._limits

    def close(self) -> None:
        with self._lock:
            if self._fd is not None:
                os.close(self._fd)
                self._fd = None

    def verify(self) -> FilesystemEvidence:
        """Check ownership, privacy, mount flags and the filesystem size bound."""
        try:
            pinned = os.fstat(self._fd)
            named = os.stat(self.path, follow_symlinks=False)
            evidence = self._filesystem(self._fd)
        except (OSError, TypeError):
            raise WorkspaceError('workspace root cannot be inspected') from None
        if ((named.st_dev, named.st_ino) != (pinned.st_dev, pinned.st_ino) or not stat.S_ISDIR(pinned.st_mode)
                or pinned.st_uid != self._euid or pinned.st_mode & 0o077):
            raise WorkspaceError('workspace root must be a private directory owned by the supervisor')
        if (type(evidence) is not FilesystemEvidence or type(evidence.flags) is not int
                or type(evidence.total_bytes) is not int):
            raise WorkspaceError('workspace filesystem evidence is unavailable')
        if evidence.flags & REQUIRED_FLAGS != REQUIRED_FLAGS:
            raise WorkspaceError('workspace filesystem must be mounted noexec, nosuid and nodev')
        if evidence.total_bytes <= 0 or (self._max_bytes is not None and evidence.total_bytes > self._max_bytes):
            raise WorkspaceError('workspace filesystem exceeds the configured size bound')
        return evidence

    def _chown(self, fd: int) -> None:
        if self._euid == 0:
            os.fchown(fd, *self._owner)

    def prepare(self, job_id: str, files: tuple[tuple[str, bytes], ...], *, links: tuple[tuple[str, str], ...] = (),
                executable: frozenset[str] = frozenset()) -> PreparedWorkspace:
        """Create a fresh job directory holding exactly the parent's agent files and links."""
        if type(job_id) is not str or _JOB_NAME.fullmatch(job_id) is None:
            raise WorkspaceError('invalid workspace job name')
        try:
            parent = identify(files, links=links, executable=executable)
        except SnapshotError:
            raise WorkspaceError('parent snapshot files are invalid') from None
        with self._lock:
            if self._fd is None:
                raise WorkspaceError('workspace root is closed')
            self.verify()
            try:
                os.mkdir(job_id, 0o700, dir_fd=self._fd)
            except FileExistsError:
                raise WorkspaceError('job workspace already exists and needs operator review') from None
            except OSError:
                raise WorkspaceError('job workspace cannot be created') from None
            try:
                job_fd = os.open(job_id, _DIRECTORY, dir_fd=self._fd)
            except OSError:
                raise WorkspaceError('job workspace cannot be opened') from None
        try:
            self._seed(job_fd, files, links, executable)
        except BaseException:
            os.close(job_fd)
            self.discard_name(job_id)
            raise
        return PreparedWorkspace(job_id, WorkspaceMount(f'{self.path}/{job_id}', self.worker_user),
                                 parent.sha256, job_fd)

    def _seed(self, job_fd: int, files: tuple[tuple[str, bytes], ...], links: tuple[tuple[str, str], ...],
              executable: frozenset[str]) -> None:
        directories = {'': job_fd}
        entries = [(path, body, None) for path, body in files] + [(path, None, target) for path, target in links]
        try:
            for path, body, target in sorted(entries, key=lambda item: item[0]):
                parts = path.split('/')
                for depth in range(1, len(parts)):
                    name = '/'.join(parts[:depth])
                    if name not in directories:
                        parent = directories['/'.join(parts[:depth - 1])]
                        os.mkdir(parts[depth - 1], 0o755, dir_fd=parent)
                        directories[name] = os.open(parts[depth - 1], _DIRECTORY, dir_fd=parent)
                        self._chown(directories[name])
                parent = directories['/'.join(parts[:-1])]
                if target is not None:
                    # The link is created, never followed by the supervisor.
                    os.symlink(target, parts[-1], dir_fd=parent)
                    if self._euid == 0:
                        os.chown(parts[-1], *self._owner, dir_fd=parent, follow_symlinks=False)
                    continue
                mode = 0o755 if path in executable else 0o644
                fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                             mode, dir_fd=parent)
                try:
                    view = memoryview(body)
                    while view:
                        view = view[os.write(fd, view):]
                    os.fchmod(fd, mode)
                    self._chown(fd)
                finally:
                    os.close(fd)
            self._chown(job_fd)
        except OSError:
            raise WorkspaceError('parent snapshot could not be written into the job workspace') from None
        finally:
            for name, fd in directories.items():
                if name:
                    os.close(fd)

    def add_files(self, workspace: PreparedWorkspace, files: tuple[tuple[str, bytes], ...]) -> None:
        """Write further trusted files (task, problem statement) next to agent/ before the worker starts."""
        if type(workspace) is not PreparedWorkspace:
            raise WorkspaceError('typed prepared workspace required')
        self._seed(workspace.descriptor, files, (), frozenset())

    def read_file(self, workspace: PreparedWorkspace, relative: str) -> bytes | None:
        """Read one regular file the worker left, without following links. Call after verified worker removal."""
        if type(workspace) is not PreparedWorkspace:
            raise WorkspaceError('typed prepared workspace required')
        parts = relative.split('/')
        opened = []
        try:
            current = workspace.descriptor
            for part in parts[:-1]:
                current = os.open(part, _DIRECTORY, dir_fd=current)
                opened.append(current)
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=current)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    return None
                with os.fdopen(os.dup(fd), 'rb') as stream:
                    return stream.read()
            finally:
                os.close(fd)
        except OSError:
            return None
        finally:
            for descriptor in opened:
                os.close(descriptor)

    def capture(self, workspace: PreparedWorkspace, *, skipped: list[str] | None = None, top: str = 'agent') -> bytes:
        """Capture agent/ (or another top directory) as canonical USTAR. Call only after verified worker removal."""
        if type(workspace) is not PreparedWorkspace:
            raise WorkspaceError('typed prepared workspace required')
        with self._lock:
            if self._fd is None:
                raise WorkspaceError('workspace root is closed')
            try:
                named = os.stat(workspace.job_id, dir_fd=self._fd, follow_symlinks=False)
                pinned = os.fstat(workspace.descriptor)
            except OSError:
                raise WorkspaceError('job workspace disappeared before capture') from None
            if (named.st_dev, named.st_ino) != (pinned.st_dev, pinned.st_ino):
                raise WorkspaceError('job workspace was replaced before capture')
        return capture_workspace(workspace.descriptor, limits=self._limits, skipped=skipped, top=top)

    def discard(self, workspace: PreparedWorkspace) -> bool:
        """Remove a job directory. Call only after verified worker removal."""
        if type(workspace) is not PreparedWorkspace:
            raise WorkspaceError('typed prepared workspace required')
        workspace.close()
        return self.discard_name(workspace.job_id)

    def discard_name(self, job_id: str) -> bool:
        if type(job_id) is not str or _JOB_NAME.fullmatch(job_id) is None:
            raise WorkspaceError('invalid workspace job name')
        with self._lock:
            if self._fd is None:
                return False
            try:
                fd = os.open(job_id, _DIRECTORY, dir_fd=self._fd)
            except FileNotFoundError:
                return True
            except OSError:
                return False
            try:
                _remove_entries(fd)
            except OSError:
                return False
            finally:
                os.close(fd)
            try:
                os.rmdir(job_id, dir_fd=self._fd)
            except OSError:
                return False
            return True
