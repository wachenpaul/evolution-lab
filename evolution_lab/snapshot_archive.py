"""Read an artifact-only USTAR export without materializing it on a filesystem.

A trusted supervisor captures the bounded bytes after it has verified process
exit. The sender lists regular files explicitly using their portable ``agent/``
paths. It must reject links and special files at source and must never follow
them during capture. Source provenance cannot be inferred from archive bytes.

The contract accepts POSIX USTAR regular entries, zero file padding, two zero
end blocks and optional zero padding to the standard 10 KiB tar record size.
Directory entries, compression and extension records are outside this contract.
Paths must fit the USTAR name and prefix fields. The returned snapshot contains
exact file bytes and a canonical identity.
"""

from __future__ import annotations

import re
import tarfile
from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO

from .snapshot import SnapshotError, SnapshotIdentity, identify


_BLOCK_SIZE = tarfile.BLOCKSIZE
_END_SIZE = 2 * _BLOCK_SIZE
_ZERO_BLOCK = bytes(_BLOCK_SIZE)
_OCTAL_FIELD = re.compile(rb" *[0-7]+[ \x00]*")
_NUMERIC_FIELDS = ((100, 108), (108, 116), (116, 124), (124, 136), (136, 148), (148, 156))
# Snapshot payload ceiling plus one header and at most one block of padding per
# file, the two end blocks and at most one record of optional terminal padding.
_MAX_ARCHIVE_BYTES = 16_777_216 + 1_000 * (2 * _BLOCK_SIZE - 1) + _END_SIZE + tarfile.RECORDSIZE - 1


@dataclass(frozen=True, slots=True)
class SnapshotArchive:
    identity: SnapshotIdentity
    files: tuple[tuple[str, bytes], ...]


def write_snapshot_archive(files: tuple[tuple[str, bytes], ...]) -> bytes:
    """Encode a canonical USTAR from bounded, already captured file bytes."""
    if type(files) is not tuple:
        raise SnapshotError('expected immutable snapshot files')
    identify(files)
    contents = BytesIO()
    with tarfile.open(fileobj=contents, mode='w', format=tarfile.USTAR_FORMAT) as archive:
        for path, body in sorted(files):
            member = tarfile.TarInfo(path)
            member.size = len(body)
            try:
                archive.addfile(member, BytesIO(body))
            except ValueError:
                raise SnapshotError('snapshot path exceeds the USTAR header limits') from None
    return contents.getvalue()


def _read_header(header: bytes) -> tarfile.TarInfo:
    if header[257:265] != tarfile.POSIX_MAGIC or header[156:157] != tarfile.REGTYPE:
        raise SnapshotError("expected a regular POSIX USTAR file entry")
    if (not header.isascii() or any(header[157:257]) or any(header[500:])
        or b"\x00" in header[:100].rstrip(b"\x00")
        or b"\x00" in header[345:500].rstrip(b"\x00")
        or any(not _OCTAL_FIELD.fullmatch(header[start:end]) for start, end in _NUMERIC_FIELDS)
        or any(byte not in b"0 \x00" for byte in header[329:345])
    ):
        raise SnapshotError("invalid or unsupported USTAR header fields")
    try:
        member = tarfile.TarInfo.frombuf(header, encoding="ascii", errors="strict")
    except tarfile.HeaderError as exc:
        raise SnapshotError("invalid USTAR header or checksum") from exc
    return member


def _read_files(archive: bytes, max_file_bytes: int) -> Iterator[tuple[str, bytes]]:
    view = memoryview(archive)
    offset = 0
    while offset < len(archive):
        body_start = offset + _BLOCK_SIZE
        header = archive[offset:body_start]
        if header == _ZERO_BLOCK:
            end = offset + _END_SIZE
            record_end = end + (-end % tarfile.RECORDSIZE)
            if len(archive) not in (end, record_end) or any(view[offset:]):
                raise SnapshotError("invalid USTAR end blocks or trailing data")
            return

        member = _read_header(header)
        if member.size > max_file_bytes:
            raise SnapshotError("oversized USTAR file body")
        body_end = body_start + member.size
        next_header = body_end + (-body_end % _BLOCK_SIZE)
        if next_header > len(archive) or any(view[body_end:next_header]):
            raise SnapshotError("truncated USTAR file body or invalid padding")
        yield member.name, archive[body_start:body_end]
        offset = next_header
    raise SnapshotError("missing USTAR end blocks")


def read_snapshot_archive(archive: bytes, *, max_files: int = 1_000,
                          max_file_bytes: int = 1_048_576,
                          max_total_bytes: int = 16_777_216) -> SnapshotArchive:
    """Return a validated snapshot or reject the entire export."""
    if type(archive) is not bytes or not _END_SIZE <= len(archive) <= _MAX_ARCHIVE_BYTES:
        raise SnapshotError("invalid or oversized USTAR archive")
    if len(archive) % _BLOCK_SIZE:
        raise SnapshotError("USTAR archive must contain whole blocks")

    files = []

    def collect() -> Iterator[tuple[str, bytes]]:
        for item in _read_files(archive, max_file_bytes):
            files.append(item)
            yield item

    identity = identify(collect(), max_files=max_files, max_file_bytes=max_file_bytes,
                        max_total_bytes=max_total_bytes)
    files.sort()
    return SnapshotArchive(identity, tuple(files))
