"""Prepare a static image context for the single reviewed snapshot fixture."""

from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
import platform
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from .evaluation import Split
from .sandbox import FixtureRequest, PinnedSandboxImage
from .snapshot import identify
from .snapshot_job import SnapshotJob


_SOURCES = Path(__file__).resolve().parents[1] / 'sandbox' / 'snapshot-fixture'
_FILE = ('agent/fixture.txt', b'Fixed Evolution Lab fixture.\n')
_BINARY = 'evolution-lab-fixture'
_BUILD_ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C', 'SOURCE_DATE_EPOCH': '0'}
CANDIDATE_SHA256 = identify((_FILE,)).sha256


def reference_job() -> SnapshotJob:
    return SnapshotJob('snapshot-fixture-v1', FixtureRequest('snapshot-fixture-v1'), Split.TRAIN, 10)


def fixture_spec(image: PinnedSandboxImage) -> dict:
    job = reference_job()
    return {'schema_version': 1, 'job_id': job.job_id, 'image_id': image.image_id,
            'candidate_sha256': CANDIDATE_SHA256, 'benchmark_suite_sha256': job.fingerprint(image),
            'job_wall_seconds': job.wall_seconds}


def _export() -> bytes:
    contents = BytesIO()
    with tarfile.open(fileobj=contents, mode='w', format=tarfile.USTAR_FORMAT) as archive:
        member = tarfile.TarInfo(_FILE[0])
        member.size = len(_FILE[1])
        archive.addfile(member, BytesIO(_FILE[1]))
    return contents.getvalue()


def _array(name: str, data: bytes) -> str:
    rows = (','.join(str(value) for value in data[index:index + 24]) for index in range(0, len(data), 24))
    return f'static const unsigned char {name}[] = {{\n' + ',\n'.join(rows) + '\n};\n'


def prepare_image_context(context: Path) -> dict:
    """Compile reviewed source into a fresh Docker context, without contacting Docker."""
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        raise ValueError('snapshot fixture context requires a Linux amd64 compiler')
    if context.exists() or context.is_symlink():
        raise ValueError('snapshot fixture context requires a fresh directory')
    source = (_SOURCES / 'worker.c').read_bytes()
    recipe = (_SOURCES / 'Dockerfile').read_bytes()
    request = reference_job().request.stdin
    archive = _export()
    with TemporaryDirectory() as directory:
        work = Path(directory)
        (work / 'worker.c').write_bytes(source)
        header = _array('fixture_request', request) + _array('fixture_export', archive)
        (work / 'fixture_bytes.h').write_text(header, encoding='ascii')
        try:
            compiler = subprocess.run(('/usr/bin/cc', '-std=c11', '-O2', '-static', '-fno-ident', '-Wall',
                                       '-Wextra', '-Werror', '-Wl,--build-id=none', '-o', _BINARY, 'worker.c'),
                                      cwd=work, env=_BUILD_ENV, stdin=subprocess.DEVNULL, capture_output=True,
                                      check=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            raise ValueError('snapshot fixture requires working static C compilation') from None
        if compiler.stderr:
            raise ValueError('snapshot fixture compiler reported diagnostics')
        executable = (work / _BINARY).read_bytes()
    context.mkdir()
    (context / 'Dockerfile').write_bytes(recipe)
    (context / _BINARY).write_bytes(executable)
    (context / _BINARY).chmod(0o555)
    return {'schema_version': 1, 'candidate_sha256': CANDIDATE_SHA256,
            'source_sha256': hashlib.sha256(source).hexdigest(),
            'dockerfile_sha256': hashlib.sha256(recipe).hexdigest(),
            'worker_sha256': hashlib.sha256(executable).hexdigest()}
