"""Install pinned engines into the user profile, without administrator rights.

``archive`` engines are release archives (for example llama.cpp's Windows CUDA
build). They are downloaded through the content-addressed store, checked by
SHA-256 and extracted with path checks. ``uv`` engines are Python packages in a
private virtual environment inside WSL2. One shared uv cache links identical
wheels (PyTorch, CUDA libraries) into every environment, so they download once.
Package resolution is frozen to the catalog date with ``--exclude-newer``.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import shlex
import shutil
import subprocess
import tarfile
import zipfile

from .catalog import Catalog, Engine
from .store import ArtifactStore


MARKER = '.evolution-lab-installed.json'


class InstallError(RuntimeError):
    """An engine could not be installed safely."""


def _safe_member(name: str) -> PurePosixPath:
    path = PurePosixPath(name.replace('\\', '/'))
    if not name or path.is_absolute() or ':' in path.parts[0] or any(part == '..' for part in path.parts):
        raise InstallError(f'archive member {name!r} leaves the install directory')
    return path


def extract(archive: Path, target: Path) -> None:
    """Extract a zip or tar archive; refuse links, devices and paths outside ``target``."""
    target.mkdir(parents=True, exist_ok=True)
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                path = _safe_member(member.filename)
                mode = member.external_attr >> 16
                if mode and (mode & 0o170000) not in (0, 0o100000, 0o040000):
                    raise InstallError(f'archive member {member.filename!r} is not a regular file')
                destination = target.joinpath(*path.parts)
                if member.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(member) as source, destination.open('wb') as sink:
                    shutil.copyfileobj(source, sink, 1024 * 1024)
                if mode & 0o111:
                    destination.chmod(0o755)
        return
    with tarfile.open(archive) as bundle:
        for member in bundle.getmembers():
            path = _safe_member(member.name)
            if not (member.isfile() or member.isdir()):
                raise InstallError(f'archive member {member.name!r} is not a regular file')
            destination = target.joinpath(*path.parts)
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            with bundle.extractfile(member) as source, destination.open('wb') as sink:
                shutil.copyfileobj(source, sink, 1024 * 1024)
            if member.mode & 0o111:
                destination.chmod(0o755)


def install_archive(engine: Engine, catalog: Catalog, store: ArtifactStore, engines_root: Path) -> Path:
    target = engines_root / engine.name / engine.version
    marker = target / MARKER
    expected = sorted(catalog.files[name].sha256 for name in engine.install.files)
    try:
        if json.loads(marker.read_text(encoding='utf-8')).get('sha256') == expected:
            return target
    except (OSError, ValueError):
        pass
    if target.exists():
        shutil.rmtree(target)
    staging = target.with_name(target.name + '.partial')
    if staging.exists():
        shutil.rmtree(staging)
    for name in engine.install.files:
        extract(store.fetch(catalog.files[name]), staging)
    binary = staging.joinpath(*PurePosixPath(engine.install.binary).parts)
    if not binary.is_file():
        raise InstallError(f'{engine.name} archive does not contain {engine.install.binary}')
    (staging / MARKER).write_text(json.dumps({'engine': engine.name, 'version': engine.version, 'sha256': expected}),
                                  encoding='utf-8')
    staging.rename(target)
    return target


class Wsl:
    """Run fixed commands in one WSL2 distribution as the default (non-root) user."""

    def __init__(self, distro: str, *, runner=subprocess.run):
        self.distro = distro
        self._run = runner

    def bash(self, script: str, *, timeout: float = 3600, check: bool = True) -> str:
        completed = self._run(['wsl.exe', '-d', self.distro, '--', 'bash', '-lc', script], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=timeout, check=False)
        output = completed.stdout.decode('utf-8', 'replace') if isinstance(completed.stdout, bytes) else completed.stdout
        if check and completed.returncode != 0:
            error = completed.stderr.decode('utf-8', 'replace') if isinstance(completed.stderr, bytes) else completed.stderr
            raise InstallError(f'WSL command failed ({completed.returncode}): {(error or "")[-2000:]}')
        return output

    def home(self) -> str:
        return self.bash('printf %s "$HOME"', timeout=60).strip()


def uv_install_script(engine: Engine, *, root: str, uv: str, exclude_newer: str) -> str:
    """The exact shell steps for one pinned Python engine inside WSL2."""
    install = engine.install
    venv = f'{root}/engines/{engine.name}/{engine.version}'
    index = ' '.join(f'--extra-index-url {shlex.quote(url)}' for url in install.index_urls)
    packages = ' '.join(shlex.quote(package) for package in install.packages)
    return '\n'.join((
        'set -euo pipefail',
        f'export UV_CACHE_DIR={shlex.quote(root)}/uv-cache UV_LINK_MODE=hardlink UV_PYTHON_INSTALL_DIR={shlex.quote(root)}/python',
        f'if [ -f {shlex.quote(venv)}/{MARKER} ]; then exit 0; fi',
        f'rm -rf {shlex.quote(venv)}',
        f'{shlex.quote(uv)} venv --seed --python {install.python} {shlex.quote(venv)}',
        f'{shlex.quote(uv)} pip install --python {shlex.quote(venv)}/bin/python --exclude-newer {shlex.quote(exclude_newer)} '
        f'{index} {packages}',
        f'printf %s {shlex.quote(json.dumps({"engine": engine.name, "version": engine.version}))} > {shlex.quote(venv)}/{MARKER}',
    ))
