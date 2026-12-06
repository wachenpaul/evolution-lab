"""Pure snapshot identity over already-exported bytes, not a filesystem sandbox.

The trusted exporter must enforce containment, never follow links and copy
bytes out of an isolated workspace before using this. Nothing here opens
paths, imports modules or executes model-generated code.

Owner decision 2026-12-05: candidates keep every file name and type. A
snapshot holds regular files (optionally executable) and symbolic links. A
link is stored as its target text and is never resolved on the trusted side.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Iterable


class SnapshotError(ValueError):
    pass


SCHEMA_VERSION = 2
KINDS = ('file', 'executable', 'link')


def storable_name(name: object) -> bool:
    """A path component that a snapshot can hold: any UTF-8 text except separators and dot names."""
    if type(name) is not str or name in ('', '.', '..') or '/' in name or '\x00' in name:
        return False
    try:
        name.encode('utf-8')
    except UnicodeEncodeError:
        return False
    return True


def _agent_path(path: str, *, file: bool = True, top: str = 'agent') -> str:
    if not isinstance(path, str) or not (path.startswith(f'{top}/') or (not file and path == top)):
        raise SnapshotError(f'expected an explicit {top}/ relative path')
    if not all(storable_name(component) for component in path.split('/')):
        raise SnapshotError('path component cannot be stored in a snapshot')
    return path


def _link_target(target: object) -> bytes:
    if type(target) is not str or not target or '\x00' in target:
        raise SnapshotError('invalid link target')
    try:
        return target.encode('utf-8')
    except UnicodeEncodeError:
        raise SnapshotError('link target cannot be stored in a snapshot') from None


@dataclass(frozen=True, slots=True)
class FileIdentity:
    path: str
    size: int
    sha256: str
    kind: str = 'file'


@dataclass(frozen=True, slots=True)
class SnapshotIdentity:
    schema_version: int
    sha256: str
    files: tuple[FileIdentity, ...]


def identify(files: Iterable[tuple[str, bytes]], *, links: Iterable[tuple[str, str]] = (),
             executable: Iterable[str] = (), max_files=None, max_file_bytes=None,
             max_total_bytes=None, top: str = 'agent') -> SnapshotIdentity:
    """Versioned canonical identity: path, kind, length and SHA-256 of each entry.

    A link's length and digest cover its UTF-8 target text. This is not a
    content safety check or attestation that the exporter captured the complete
    executable dependency set. Runtime and checkpoint identity must be pinned
    separately; approval and snapshot storage are outside this module. Every
    path lies below ``top``: agent/ for agents, task/ for a task repository.
    """
    if not storable_name(top):
        raise SnapshotError('invalid snapshot top directory')
    # Each cap is optional; None means unlimited (owner decision 2026-12-05).
    for name, value in [('max_files', max_files), ('max_file_bytes', max_file_bytes),
                        ('max_total_bytes', max_total_bytes)]:
        if value is not None and (type(value) is not int or value < 1):
            raise SnapshotError(f'invalid {name}')
    executable = frozenset(executable)
    entries = []
    seen = set()
    directories = set()
    total = 0

    def add(path: str, body: bytes, kind: str) -> None:
        nonlocal total
        if max_files is not None and len(entries) >= max_files:
            raise SnapshotError('too many files')
        path = _agent_path(path, top=top)
        if path in seen or path in directories:
            raise SnapshotError('duplicate or file-directory collision')
        segments = path.split('/')
        for i in range(1, len(segments)):
            directory = '/'.join(segments[:i])
            if directory in seen:
                raise SnapshotError('directory collision')
            directories.add(directory)
        if max_file_bytes is not None and len(body) > max_file_bytes:
            raise SnapshotError('oversized file body')
        total += len(body)
        if max_total_bytes is not None and total > max_total_bytes:
            raise SnapshotError('snapshot size limit exceeded')
        seen.add(path)
        entries.append(FileIdentity(path, len(body), hashlib.sha256(body).hexdigest(), kind))

    for path, body in files:
        if type(body) is not bytes:
            raise SnapshotError('invalid file body')
        add(path, body, 'executable' if path in executable else 'file')
    for path, target in links:
        add(path, _link_target(target), 'link')
    if not executable <= {item.path for item in entries if item.kind == 'executable'}:
        raise SnapshotError('executable mark without a regular file')
    if not entries:
        raise SnapshotError('empty snapshot')
    if any(directory in seen for directory in directories):
        raise SnapshotError('directory collision')
    entries.sort(key=lambda f: f.path)
    payload = {'schema_version': SCHEMA_VERSION,
               'entries': [[f.path, f.kind, f.size, f.sha256] for f in entries]}
    canonical = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode('ascii')
    return SnapshotIdentity(SCHEMA_VERSION, hashlib.sha256(canonical).hexdigest(), tuple(entries))
