"""Build static repository-owned fixture workers into fresh scratch contexts."""

from __future__ import annotations

import hashlib
from pathlib import Path
import platform
import subprocess
from tempfile import TemporaryDirectory


FIXTURE_SOURCES = Path(__file__).resolve().parents[1] / 'sandbox'
_RECIPE = FIXTURE_SOURCES / 'snapshot-fixture' / 'Dockerfile'
_BINARY = 'evolution-lab-fixture'
_BUILD_ENV = {'PATH': '/usr/bin:/bin', 'LANG': 'C', 'SOURCE_DATE_EPOCH': '0'}


def build_static_fixture_context(context: Path, source: Path, *, header: str = '') -> dict:
    """Compile reviewed source into a fresh Docker context without contacting Docker."""
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        raise ValueError('fixture context requires a Linux amd64 compiler')
    if context.exists() or context.is_symlink():
        raise ValueError('fixture context requires a fresh directory')
    code = source.read_bytes()
    recipe = _RECIPE.read_bytes()
    with TemporaryDirectory() as directory:
        work = Path(directory)
        (work / 'worker.c').write_bytes(code)
        if header:
            (work / 'fixture_bytes.h').write_text(header, encoding='ascii')
        try:
            compiler = subprocess.run(('/usr/bin/cc', '-std=c11', '-O2', '-static', '-fno-ident', '-Wall',
                                       '-Wextra', '-Werror', '-Wl,--build-id=none', '-o', _BINARY, 'worker.c'),
                                      cwd=work, env=_BUILD_ENV, stdin=subprocess.DEVNULL, capture_output=True,
                                      check=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            raise ValueError('fixture requires working static C compilation') from None
        if compiler.stderr:
            raise ValueError('fixture compiler reported diagnostics')
        executable = (work / _BINARY).read_bytes()
    context.mkdir()
    (context / 'Dockerfile').write_bytes(recipe)
    (context / _BINARY).write_bytes(executable)
    (context / _BINARY).chmod(0o555)
    return {'schema_version': 1, 'source_sha256': hashlib.sha256(code).hexdigest(),
            'dockerfile_sha256': hashlib.sha256(recipe).hexdigest(),
            'worker_sha256': hashlib.sha256(executable).hexdigest()}
