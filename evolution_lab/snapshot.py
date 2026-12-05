"""Pure snapshot identity over already-exported bytes, not a filesystem sandbox.

The trusted exporter must enforce containment, reject symlinks/hardlinks and
special files, and copy bytes out of an isolated workspace before using this.
Nothing here opens paths, imports modules or executes model-generated code.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
from typing import Iterable


class SnapshotError(ValueError):
    pass


_COMPONENT = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}\Z')
_SUFFIXES = frozenset({'.py','.md','.txt','.json','.toml','.yaml','.yml'})
_RESERVED = frozenset({'CON','PRN','AUX','NUL','CLOCK$',
                       *(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))})
_BLOCKED = frozenset({'__pycache__','venv','node_modules','secrets','credentials','id_rsa','id_ed25519'})


def _portable_agent_path(path: str, *, file: bool = True) -> str:
    # Deliberately narrow portable v1 grammar. No normalization of untrusted input.
    if not isinstance(path,str) or len(path)>512 or not (path.startswith('agent/') or (not file and path == 'agent')):
        raise SnapshotError('expected an explicit agent/ relative path')
    parts=path.split('/')
    for component in parts:
        if (not _COMPONENT.fullmatch(component) or component.endswith('.')
            or component.split('.')[0].upper() in _RESERVED
            or component.casefold() in _BLOCKED):
            raise SnapshotError('nonportable or protected path component')
    name=parts[-1]
    if file and ('.' not in name or '.'+name.rsplit('.',1)[-1].lower() not in _SUFFIXES):
        raise SnapshotError('unsupported file type for v1 snapshot')
    return path


@dataclass(frozen=True, slots=True)
class FileIdentity:
    path: str
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class SnapshotIdentity:
    schema_version: int
    sha256: str
    files: tuple[FileIdentity,...]


def identify(files: Iterable[tuple[str,bytes]], *, max_files=None,
             max_file_bytes=None, max_total_bytes=None) -> SnapshotIdentity:
    """Versioned canonical identity: path, length and SHA-256 of exact bytes.

    This is not a content safety check or attestation that the exporter captured
    the complete executable dependency set. Runtime and checkpoint identity must
    be separately pinned; approval and snapshot storage are outside this module.
    """
    # Each cap is optional; None means unlimited (owner decision 2026-12-05).
    for name,value in [('max_files',max_files),('max_file_bytes',max_file_bytes),('max_total_bytes',max_total_bytes)]:
        if value is not None and (type(value) is not int or value<1):
            raise SnapshotError(f'invalid {name}')
    entries=[]; seen=set(); directories=set(); canonical_dirs={}; total=0
    for path,body in files:
        if max_files is not None and len(entries)>=max_files:
            raise SnapshotError('too many files')
        path=_portable_agent_path(path)
        key=path.casefold()
        if key in seen or key in directories:
            raise SnapshotError('duplicate or file-directory collision')
        segments=path.split('/')
        for i in range(1,len(segments)):
            directory='/'.join(segments[:i]); dkey=directory.casefold()
            if dkey in seen or (dkey in canonical_dirs and canonical_dirs[dkey]!=directory):
                raise SnapshotError('directory collision')
            canonical_dirs[dkey]=directory
            directories.add(dkey)
        if type(body) is not bytes or (max_file_bytes is not None and len(body)>max_file_bytes):
            raise SnapshotError('invalid or oversized file body')
        total+=len(body)
        if max_total_bytes is not None and total>max_total_bytes:
            raise SnapshotError('snapshot size limit exceeded')
        seen.add(key)
        entries.append(FileIdentity(path,len(body),hashlib.sha256(body).hexdigest()))
    if not entries:
        raise SnapshotError('empty snapshot')
    entries.sort(key=lambda f:f.path)
    payload={'schema_version':1,'files':[[f.path,f.size,f.sha256] for f in entries]}
    canonical=json.dumps(payload,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode('ascii')
    return SnapshotIdentity(1,hashlib.sha256(canonical).hexdigest(),tuple(entries))
