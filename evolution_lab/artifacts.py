"""Portable artifact names and bounded formats accepted by the activity archive."""

from dataclasses import dataclass
from enum import Enum
from pathlib import PurePosixPath
import re
import struct
import zlib

from .snapshot_archive import read_snapshot_archive


class ArtifactKind(str, Enum):
    TEXT = 'text'
    DIFF = 'diff'
    PNG = 'png'
    SNAPSHOT = 'snapshot'


_SUFFIXES = {
    ArtifactKind.TEXT: {'.txt', '.json', '.md', '.log'},
    ArtifactKind.DIFF: {'.diff', '.patch'},
    ArtifactKind.PNG: {'.png'},
    ArtifactKind.SNAPSHOT: {'.tar'},
}
_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,95}')
_MAX_PIXELS = 16_777_216


@dataclass(frozen=True, slots=True)
class ArtifactInfo:
    name: str
    kind: ArtifactKind

    def __post_init__(self):
        if (type(self.name) is not str or _NAME.fullmatch(self.name) is None
                or type(self.kind) is not ArtifactKind
                or PurePosixPath(self.name).suffix.lower() not in _SUFFIXES[self.kind]):
            raise ValueError('invalid artifact name or format')


def validate_artifact(info: ArtifactInfo, body: bytes) -> str | None:
    """Check the format and return a canonical snapshot digest when available."""
    if type(info) is not ArtifactInfo or type(body) is not bytes:
        raise ValueError('artifact requires typed metadata and immutable bytes')
    if info.kind is ArtifactKind.SNAPSHOT:
        return read_snapshot_archive(body).identity.sha256
    if info.kind in (ArtifactKind.TEXT, ArtifactKind.DIFF):
        if b'\x00' in body:
            raise ValueError('text artifact contains a NUL byte')
        body.decode('utf-8')
        return None

    if len(body) < 33 or not body.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'):
        raise ValueError('invalid PNG header')
    width, height = struct.unpack_from('>II', body, 16)
    checksum = struct.unpack_from('>I', body, 29)[0]
    if not width or not height or width * height > _MAX_PIXELS or zlib.crc32(body[12:29]) != checksum:
        raise ValueError('invalid PNG dimensions or header checksum')
    return None
