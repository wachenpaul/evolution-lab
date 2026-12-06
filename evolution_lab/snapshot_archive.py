"""Read an artifact-only tar export without materializing it on a filesystem.

A trusted supervisor captures the bytes after it has verified process exit.
The archive lists regular files and symbolic links below one top directory, ``agent/`` by
default. Links are
recorded as target text and are never resolved here. Source provenance cannot
be inferred from archive bytes.

The contract is the canonical POSIX encoding that ``write_snapshot_archive``
produces: USTAR headers, PAX extended headers only for names or link targets
that USTAR cannot hold, zero file padding, two zero end blocks and optional
zero padding to the standard 10 KiB tar record size. The reader parses in
memory and accepts an archive only if re-encoding its entries reproduces it
byte for byte, so directory entries, compression and every other extension
are rejected. The returned snapshot contains exact file bytes, link targets,
executable marks and a canonical identity.
"""

from __future__ import annotations

import tarfile
from dataclasses import dataclass, field
from io import BytesIO

from .snapshot import SnapshotError, SnapshotIdentity, identify


_BLOCK_SIZE = tarfile.BLOCKSIZE
_END_SIZE = 2 * _BLOCK_SIZE
_FILE_MODE = 0o644
_EXECUTABLE_MODE = 0o755
_LINK_MODE = 0o777


@dataclass(frozen=True, slots=True)
class SnapshotArchive:
    identity: SnapshotIdentity
    files: tuple[tuple[str, bytes], ...]
    links: tuple[tuple[str, str], ...] = ()
    executable: frozenset[str] = field(default_factory=frozenset)


def _encode(members: list[tuple[str, bytes | None, str | None]], executable: frozenset[str]) -> bytes:
    # Plain USTAR when every name and target fits, so older exports stay byte-identical; PAX otherwise.
    for format, encoding in ((tarfile.USTAR_FORMAT, 'ascii'), (tarfile.PAX_FORMAT, 'utf-8')):
        contents = BytesIO()
        try:
            with tarfile.open(fileobj=contents, mode='w', format=format, encoding=encoding) as archive:
                for path, body, target in members:
                    member = tarfile.TarInfo(path)
                    if target is None:
                        member.size = len(body)
                        member.mode = _EXECUTABLE_MODE if path in executable else _FILE_MODE
                        archive.addfile(member, BytesIO(body))
                    else:
                        member.type = tarfile.SYMTYPE
                        member.linkname = target
                        member.mode = _LINK_MODE
                        archive.addfile(member)
        except (ValueError, UnicodeError):
            continue
        return contents.getvalue()
    raise SnapshotError('snapshot entries cannot be encoded')


def write_snapshot_archive(files: tuple[tuple[str, bytes], ...], *, links: tuple[tuple[str, str], ...] = (),
                           executable: frozenset[str] = frozenset(), top: str = 'agent') -> bytes:
    """Encode a canonical tar from already captured file bytes and link targets."""
    if type(files) is not tuple or type(links) is not tuple:
        raise SnapshotError('expected immutable snapshot entries')
    identify(files, links=links, executable=executable, top=top)
    members = [(path, body, None) for path, body in files] + [(path, None, target) for path, target in links]
    return _encode(sorted(members, key=lambda item: item[0]), frozenset(executable))


def read_snapshot_archive(archive: bytes, *, max_files: int | None = None,
                          max_file_bytes: int | None = None,
                          max_total_bytes: int | None = None, top: str = 'agent') -> SnapshotArchive:
    """Return a validated snapshot or reject the entire export. Caps are optional."""
    if type(archive) is not bytes or len(archive) < _END_SIZE or len(archive) % _BLOCK_SIZE:
        raise SnapshotError('invalid tar archive length')
    files, links, executable, order = [], [], set(), []
    try:
        with tarfile.open(fileobj=BytesIO(archive), mode='r:', encoding='utf-8', errors='strict') as reader:
            for member in reader:
                if member.isreg():
                    if max_file_bytes is not None and member.size > max_file_bytes:
                        raise SnapshotError('oversized tar file body')
                    if member.mode == _EXECUTABLE_MODE:
                        executable.add(member.name)
                    files.append((member.name, reader.extractfile(member).read()))
                    order.append((member.name, files[-1][1], None))
                elif member.issym():
                    links.append((member.name, member.linkname))
                    order.append((member.name, None, member.linkname))
                else:
                    raise SnapshotError('snapshot holds only regular files and symbolic links')
            content_end = reader.offset
    except (tarfile.TarError, UnicodeError, EOFError, OSError):
        raise SnapshotError('invalid tar archive') from None
    identity = identify(files, links=links, executable=executable, max_files=max_files,
                        max_file_bytes=max_file_bytes, max_total_bytes=max_total_bytes, top=top)
    files.sort()
    links.sort()
    snapshot = SnapshotArchive(identity, tuple(files), tuple(links), frozenset(executable))
    # Entry order is free; every other byte must match the canonical encoding.
    canonical = _encode(order, snapshot.executable)
    if (len(archive) < content_end + _END_SIZE or not canonical.startswith(archive)
            or any(canonical[len(archive):])):
        raise SnapshotError('tar archive is not in canonical snapshot form')
    return snapshot
