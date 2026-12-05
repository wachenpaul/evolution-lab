"""The pinned benchmark catalog: files, engines and served profiles.

The catalog is reviewed data in Git. Every download is pinned by URL or
Hugging Face commit, size and SHA-256. Every installed engine is pinned to one
release archive. An ``external`` engine is one the owner installed already (the
Unsloth reference); it is found, never installed, and its version is recorded.

A profile names one engine, the files it serves and its fixed launch
arguments. The first argument is always the engine's ``binary``. Placeholders
are limited to ``{port}``, ``{models}`` (the profile's linked model directory),
``{engine}`` (the engine's install directory), ``{data}`` (a private state
directory for the engine) and ``{threads}`` (physical CPU cores).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path, PurePosixPath
import re

from .store import Artifact, huggingface


INSTALL_KINDS = ('archive', 'external')
PLACEHOLDERS = ('port', 'models', 'engine', 'data', 'threads')
ENGINE_ENV_PLACEHOLDERS = ('engine', 'data')
CANDIDATE_PLACEHOLDERS = ('home', 'localappdata')
_ID = re.compile(r'[a-z0-9][a-z0-9._-]{0,63}')
_PLACEHOLDER = re.compile(r'\{([a-z]+)\}')
_SHA256 = re.compile(r'[0-9a-f]{64}')
_ENV_NAME = re.compile(r'[A-Z][A-Z0-9_]{0,63}')
DEFAULT_CATALOG = Path(__file__).with_name('catalog.json')


class CatalogError(ValueError):
    """The catalog is malformed or pins something unsafe."""


def _id(value, label):
    if type(value) is not str or _ID.fullmatch(value) is None:
        raise CatalogError(f'invalid {label} {value!r}')
    return value


def _relative(value, label):
    path = PurePosixPath(value) if type(value) is str else None
    if (path is None or not value or path.is_absolute() or '\\' in value or ':' in value
            or any(part in ('', '.', '..') for part in path.parts)):
        raise CatalogError(f'invalid {label} {value!r}')
    return value


def _strings(value, label, allowed):
    if not isinstance(value, list) or not value or any(type(item) is not str or '\0' in item for item in value):
        raise CatalogError(f'{label} must be a non-empty list of strings')
    for item in value:
        for placeholder in _PLACEHOLDER.findall(item):
            if placeholder not in allowed:
                raise CatalogError(f'{label} uses unknown placeholder {{{placeholder}}}')
    return tuple(value)


def _environment(value, label):
    if not isinstance(value, dict) or any(type(key) is not str or type(item) is not str
                                          or _ENV_NAME.fullmatch(key) is None for key, item in value.items()):
        raise CatalogError(f'{label} has invalid environment settings')
    _strings(list(value.values()) or [''], label, ENGINE_ENV_PLACEHOLDERS)
    return dict(value)


@dataclass(frozen=True, slots=True)
class Install:
    kind: str
    binary: str
    files: tuple[str, ...] = ()
    links: dict[str, str] = field(default_factory=dict)
    setup: tuple[tuple[str, ...], ...] = ()
    candidates: tuple[str, ...] = ()
    running_port: int | None = None
    running_marker: str | None = None
    requires: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Engine:
    name: str
    version: str
    license: str
    source: str
    install: Install
    env: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Profile:
    id: str
    engine: str
    served_model: str
    layout: dict[str, str]
    args: tuple[str, ...]
    stop_args: tuple[str, ...] = ()
    api_key_pattern: str | None = None
    ready_timeout_s: int = 1800
    remote_code: dict[str, str] = field(default_factory=dict)
    port: int = 18080
    description: str = ''


@dataclass(frozen=True, slots=True)
class Catalog:
    files: dict[str, Artifact]
    engines: dict[str, Engine]
    profiles: tuple[Profile, ...]
    model_family: str

    def profile(self, profile_id: str) -> Profile:
        for profile in self.profiles:
            if profile.id == profile_id:
                return profile
        raise CatalogError(f'unknown profile {profile_id!r}')

    def artifacts_for(self, profiles) -> dict[str, Artifact]:
        """Files the selected profiles and their engines need, each named once."""
        names = set()
        for profile in profiles:
            names.update(profile.layout.values())
            install = self.engines[profile.engine].install
            names.update(install.files)
            names.update(install.links.values())
        return {name: self.files[name] for name in sorted(names)}


def _artifact(name, data):
    try:
        if data.get('source') == 'hf':
            return huggingface(data['repo'], data['revision'], data['path'], data['sha256'], data['size'])
        if data.get('source') == 'url':
            return Artifact(data['url'], data['sha256'], data['size'])
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise CatalogError(f'invalid file {name}: {error}') from None
    raise CatalogError(f'file {name} needs source "hf" or "url"')


def _install(name, data, files):
    if not isinstance(data, dict) or data.get('kind') not in INSTALL_KINDS:
        raise CatalogError(f'engine {name} has an invalid install kind')
    kind, binary = data['kind'], data.get('binary')
    if type(binary) is not str or not binary:
        raise CatalogError(f'engine {name} needs a binary')
    links = data.get('links', {})
    if not isinstance(links, dict):
        raise CatalogError(f'engine {name} links must map paths to file IDs')
    for path, file_id in links.items():
        _relative(path, f'{name} link')
        if file_id not in files:
            raise CatalogError(f'engine {name} links unknown file {file_id!r}')
    install = Install(kind, binary, tuple(data.get('files', ())), dict(links),
                      tuple(_strings(step, f'{name} setup step', ('engine',)) for step in data.get('setup', ())),
                      tuple(data.get('candidates', ())), data.get('running_port'), data.get('running_marker'),
                      tuple(data.get('requires', ())))
    if any(type(dll) is not str or re.fullmatch(r'[A-Za-z0-9_.-]{1,64}\.dll', dll) is None for dll in install.requires):
        raise CatalogError(f'engine {name} requires names system DLLs only')
    for file_id in install.files:
        if file_id not in files:
            raise CatalogError(f'engine {name} installs unknown file {file_id!r}')
    if kind == 'archive':
        _relative(binary, f'{name} binary')
        if not install.files or install.candidates or install.running_port is not None:
            raise CatalogError(f'engine {name} archive install needs files and no external settings')
        for step in install.setup:
            if step[0] != binary:
                raise CatalogError(f'engine {name} setup steps must run the engine binary')
    else:
        if (re.fullmatch(r'[A-Za-z0-9._-]{1,64}', binary) is None or install.files or install.links
                or install.setup):
            raise CatalogError(f'engine {name} external install names a program and installs nothing')
        _strings(list(install.candidates) or [binary], f'{name} candidates', CANDIDATE_PLACEHOLDERS)
        port, marker = install.running_port, install.running_marker
        if (port is None) != (marker is None) or (port is not None and (
                type(port) is not int or not 1024 <= port <= 65535 or type(marker) is not str
                or re.fullmatch(r'[A-Za-z0-9._-]{3,64}', marker) is None)):
            raise CatalogError(f'engine {name} running instance needs a port and a path marker')
    return install


def _profile(data, files, engines):
    if not isinstance(data, dict):
        raise CatalogError('profiles must be objects')
    profile_id = _id(data.get('id'), 'profile ID')
    engine = engines.get(data.get('engine'))
    if engine is None:
        raise CatalogError(f'profile {profile_id} uses an unknown engine')
    layout = data.get('layout', {})
    if not isinstance(layout, dict):
        raise CatalogError(f'profile {profile_id} layout must map paths to file IDs')
    for path, name in layout.items():
        _relative(path, f'{profile_id} layout path')
        if name not in files:
            raise CatalogError(f'profile {profile_id} links unknown file {name!r}')
    args = _strings(data.get('args'), f'profile {profile_id} arguments', PLACEHOLDERS)
    stop = _strings(data['stop_args'], f'profile {profile_id} stop arguments', PLACEHOLDERS) \
        if 'stop_args' in data else ()
    if args[0] != engine.install.binary or (stop and stop[0] != engine.install.binary):
        raise CatalogError(f'profile {profile_id} must start with the engine binary {engine.install.binary!r}')
    pattern = data.get('api_key_pattern')
    if pattern is not None:
        try:
            compiled = re.compile(pattern)
        except (re.error, TypeError):
            raise CatalogError(f'profile {profile_id} has an invalid API key pattern') from None
        if compiled.groups != 1:
            raise CatalogError(f'profile {profile_id} API key pattern needs exactly one group')
    remote = data.get('remote_code', {})
    if not isinstance(remote, dict) or any(_SHA256.fullmatch(value or '') is None for value in remote.values()):
        raise CatalogError(f'profile {profile_id} must pin remote code by SHA-256')
    for path in remote:
        _relative(path, f'{profile_id} remote code path')
    served = data.get('served_model')
    if type(served) is not str or len(served) > 128 or (served != 'auto' and 'qwen4' not in served.lower()):
        raise CatalogError(f'profile {profile_id} must serve an explicitly named Qwen4 model or "auto"')
    timeout, port = data.get('ready_timeout_s', 1800), data.get('port', 18080)
    if type(timeout) is not int or not 30 <= timeout <= 7200 or type(port) is not int or not 1024 <= port <= 65535:
        raise CatalogError(f'profile {profile_id} has an invalid timeout or port')
    return Profile(profile_id, engine.name, served, dict(layout), args, stop, pattern, timeout, dict(remote), port,
                   str(data.get('description', '')))


def load_catalog(path: str | Path = DEFAULT_CATALOG) -> Catalog:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise CatalogError(f'catalog cannot be read: {error}') from None
    if not isinstance(data, dict) or data.get('schema_version') != 2:
        raise CatalogError('unsupported catalog schema')
    files = {_id(name, 'file ID'): _artifact(name, entry) for name, entry in data.get('files', {}).items()}
    engines = {}
    for name, entry in data.get('engines', {}).items():
        _id(name, 'engine ID')
        if not isinstance(entry, dict):
            raise CatalogError(f'engine {name} must be an object')
        install = _install(name, entry.get('install'), files)
        for label in ('version', 'license', 'source'):
            if type(entry.get(label)) is not str or not entry[label]:
                raise CatalogError(f'engine {name} needs a {label}')
        engines[name] = Engine(name, entry['version'], entry['license'], entry['source'], install,
                               _environment(entry.get('env', {}), f'engine {name}'))
    profiles = tuple(_profile(entry, files, engines) for entry in data.get('profiles', ()))
    if len({profile.id for profile in profiles}) != len(profiles):
        raise CatalogError('profile IDs must be unique')
    family = data.get('model_family')
    if type(family) is not str or 'qwen4' not in family.lower():
        raise CatalogError('the catalog must name its Qwen4 model family')
    return Catalog(files, engines, profiles, family)


def render(arguments, values: dict[str, str]) -> list[str]:
    """Fill the fixed placeholders; anything else in the arguments stays literal."""
    missing = {name for arg in arguments for name in _PLACEHOLDER.findall(arg)} - values.keys()
    if missing:
        raise CatalogError(f'missing launch values: {", ".join(sorted(missing))}')
    return [_PLACEHOLDER.sub(lambda match: values[match.group(1)], arg) for arg in arguments]


def render_args(profile: Profile, values: dict[str, str]) -> list[str]:
    return render(profile.args, values)
