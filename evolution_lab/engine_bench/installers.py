"""Install pinned engines into the user profile, without administrator rights.

``archive`` engines are release archives (llama.cpp's Windows CUDA build,
Strata's Terminal). They come from the content-addressed store, are checked by
SHA-256 and extracted with path checks. Package files an engine installs
itself (Strata's signed engine package) are linked from the store into the
install directory and handed to the engine's own offline installer in a fixed
setup step. ``external`` engines (the Unsloth reference) are found where the
owner installed them; nothing is installed or updated for them.
"""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tarfile
import zipfile

from .catalog import Catalog, Engine, render
from .store import ArtifactStore


MARKER = '.evolution-lab-installed.json'


class InstallError(RuntimeError):
    """An engine could not be installed safely."""


class NotInstalled(InstallError):
    """An external engine is not present on this computer."""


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


def engine_environment(engine: Engine, values: dict[str, str]) -> dict[str, str]:
    """The engine's fixed environment settings on top of the benchmark's own environment."""
    return {**os.environ, **{key: render([value], values)[0] for key, value in engine.env.items()}}


def install_archive(engine: Engine, catalog: Catalog, store: ArtifactStore, engines_root: Path, *,
                    data_dir: Path | None = None, runner=subprocess.run, log=print) -> Path:
    """Extract once, link package files, run the fixed setup steps, then mark the install complete."""
    target = engines_root / engine.name / engine.version
    marker = target / MARKER
    expected = sorted({catalog.files[name].sha256 for name in (*engine.install.files, *engine.install.links.values())})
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
    staging.rename(target)
    if engine.install.links:
        store.materialize(target, {path: catalog.files[name] for path, name in engine.install.links.items()})
    values = {'engine': str(target), 'data': str(data_dir or target / 'data')}
    environment = engine_environment(engine, values)
    for step in engine.install.setup:
        argv = render(step, values)
        argv[0] = str(target.joinpath(*PurePosixPath(argv[0]).parts))
        log(f'  setup: {" ".join(argv[1:])}')
        completed = runner(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=1800, check=False,
                           env=environment, cwd=str(target))
        if completed.returncode != 0:
            output = (completed.stdout or b'') + (completed.stderr or b'')
            text = output.decode('utf-8', 'replace') if isinstance(output, bytes) else str(output)
            raise InstallError(f'{engine.name} setup step failed ({completed.returncode}): {text[-2000:]}')
    marker.write_text(json.dumps({'engine': engine.name, 'version': engine.version, 'sha256': expected}),
                      encoding='utf-8')
    return target


def find_external(engine: Engine, environ=None, which=shutil.which) -> Path:
    """Locate an engine the owner installed: the fixed candidate paths first, then ``PATH``."""
    environ = os.environ if environ is None else environ
    values = {'home': environ.get('USERPROFILE') or str(Path.home()), 'localappdata': environ.get('LOCALAPPDATA', '')}
    for candidate in engine.install.candidates:
        if '{localappdata}' in candidate and not values['localappdata']:
            continue
        path = Path(render([candidate], values)[0])
        if path.is_file():
            return path
    found = which(engine.install.binary)
    if found:
        return Path(found)
    raise NotInstalled(f'{engine.name} is not installed on this computer')
