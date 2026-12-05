"""Package the reviewed coding reference with a minimal Debian CPython runtime."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import platform
import shutil

from .fixture_image import FIXTURE_SOURCES
from .run_manifest import SHA256
from .sandbox import CODING_SOURCE_LABEL


_PYTHON = Path('/usr/bin/python3.13')
_LIB = Path('/usr/lib/python3.13')
_SHARED_LIBRARIES = tuple(Path('/lib/x86_64-linux-gnu') / name for name in ('libm.so.6', 'libz.so.1', 'libexpat.so.1', 'libc.so.6'))
_LOADER = Path('/lib64/ld-linux-x86-64.so.2')
_MODULES = ('_collections_abc', 'abc', 'codecs', 'copyreg', 'decimal', 'enum', 'functools', 'io', 'keyword',
            'linecache', 'numbers', 'operator', 'os', 'reprlib', 'types', 'warnings', 'zipimport')
_PACKAGES = ('collections', 'encodings', 'importlib', 'json', 're')
_IMAGE_FILES = FIXTURE_SOURCES / 'coding-fixture'
REFERENCE_SOURCE = Path(__file__).with_name('coding_reference.py')


def reference_source_sha256() -> str:
    return hashlib.sha256(REFERENCE_SOURCE.read_bytes()).hexdigest()


def prepare_coding_context(context: Path, *, source: Path | None = None, expected_sha256: str | None = None) -> dict:
    """Copy an explicit runtime allowlist into a new scratch build context."""
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        raise ValueError('coding reference image requires a Debian-compatible Linux amd64 CPython 3.13 runtime')
    if ((source is None) != (expected_sha256 is None) or (expected_sha256 is not None
                                                          and (type(expected_sha256) is not str or not SHA256.fullmatch(expected_sha256)))):
        raise ValueError('reviewed candidate source and its retained SHA-256 are both required')
    source = REFERENCE_SOURCE if source is None else source
    if not source.is_file():
        raise ValueError('candidate source must be a regular file')
    with source.open('rb') as stream:
        code = stream.read(65_537)
    code_sha = hashlib.sha256(code).hexdigest()
    if not 1 <= len(code) <= 65_536 or (expected_sha256 is not None and code_sha != expected_sha256):
        raise ValueError('candidate source length or digest differs from the reviewed input')
    paths = [(_PYTHON, Path('/usr/bin/python3.13')), (_LOADER, _LOADER)]
    paths.extend((path, path) for path in _SHARED_LIBRARIES)
    paths.extend((path, path) for path in (_LIB / f'{name}.py' for name in _MODULES))
    paths.extend((path, path) for name in _PACKAGES for path in sorted((_LIB / name).glob('*.py')))
    decimal = _LIB / 'lib-dynload' / '_decimal.cpython-313-x86_64-linux-gnu.so'
    paths.append((decimal, decimal))
    if any(not source.is_file() for source, _ in paths):
        raise ValueError('missing a required library in the supported CPython 3.13 runtime')

    context.mkdir()
    root = context / 'rootfs'
    (root / 'usr/local/bin').mkdir(parents=True)
    (root / 'usr/local/lib/evolution-lab').mkdir(parents=True)
    digest = hashlib.sha256()
    for source, absolute in sorted(paths, key=lambda item: item[1]):
        target = root / absolute.relative_to('/')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        target.chmod(0o444)
        digest.update(absolute.as_posix().encode('ascii') + b'\0' + hashlib.sha256(target.read_bytes()).digest())
    for directory, _, _ in os.walk(root):
        Path(directory).chmod(0o755)
    (root / _PYTHON.relative_to('/')).chmod(0o555)
    (root / _LOADER.relative_to('/')).chmod(0o555)
    shutil.copyfile(_IMAGE_FILES / 'entrypoint.py', context / 'entrypoint.py')
    (context / 'coding_reference.py').write_bytes(code)
    recipe = (_IMAGE_FILES / 'Dockerfile').read_bytes() + f'LABEL {CODING_SOURCE_LABEL}="{code_sha}"\n'.encode('ascii')
    (context / 'Dockerfile').write_bytes(recipe)
    return {'schema_version': 1, 'candidate_sha256': code_sha,
            'runtime_sha256': digest.hexdigest(),
            'entrypoint_sha256': hashlib.sha256((context / 'entrypoint.py').read_bytes()).hexdigest(),
            'dockerfile_sha256': hashlib.sha256(recipe).hexdigest()}
