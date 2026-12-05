"""The pinned benchmark catalog: files, engines and served profiles.

The catalog is reviewed data in Git. Every download is pinned by URL or
Hugging Face commit, size and SHA-256. Every engine is pinned to one release.
A profile names one engine, the files it serves and its fixed launch
arguments. Placeholders in arguments are limited to ``{port}``, ``{models}``
(the profile's linked model directory), ``{engine}`` (the engine's install
directory) and ``{threads}`` (physical CPU cores for offloaded experts).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path, PurePosixPath
import re

from .store import Artifact, huggingface


PLATFORMS = ('windows', 'wsl')
INSTALL_KINDS = ('archive', 'uv', 'external')
PLACEHOLDERS = ('port', 'models', 'engine', 'threads')
_ID = re.compile(r'[a-z0-9][a-z0-9._-]{0,63}')
_PLACEHOLDER = re.compile(r'\{([a-z]+)\}')
_PACKAGE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._-]+\])?==[A-Za-z0-9.+!_-]+')
_SHA256 = re.compile(r'[0-9a-f]{64}')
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


@dataclass(frozen=True, slots=True)
class Install:
    kind: str
    files: tuple[str, ...] = ()
    binary: str | None = None
    python: str | None = None
    packages: tuple[str, ...] = ()
    index_urls: tuple[str, ...] = ()
    note: str | None = None


@dataclass(frozen=True, slots=True)
class Engine:
    name: str
    platform: str
    version: str
    license: str
    install: Install
    source: str


@dataclass(frozen=True, slots=True)
class Profile:
    id: str
    engine: str
    served_model: str
    layout: dict[str, str]
    args: tuple[str, ...]
    ready_timeout_s: int = 1800
    remote_code: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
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
            names.update(self.engines[profile.engine].install.files)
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


def _install(name, data):
    if not isinstance(data, dict) or data.get('kind') not in INSTALL_KINDS:
        raise CatalogError(f'engine {name} has an invalid install kind')
    kind = data['kind']
    install = Install(kind, tuple(data.get('files', ())), data.get('binary'), data.get('python'),
                      tuple(data.get('packages', ())), tuple(data.get('index_urls', ())), data.get('note'))
    if kind == 'archive' and (not install.files or install.binary is None):
        raise CatalogError(f'engine {name} archive install needs files and a binary')
    if kind == 'uv':
        if re.fullmatch(r'3\.(1[0-4])', install.python or '') is None or not install.packages:
            raise CatalogError(f'engine {name} uv install needs a Python 3.10–3.14 version and packages')
        for package in install.packages:
            if type(package) is not str or _PACKAGE.fullmatch(package) is None:
                raise CatalogError(f'engine {name} package {package!r} must be pinned with ==')
        for url in install.index_urls:
            if type(url) is not str or not url.startswith('https://'):
                raise CatalogError(f'engine {name} index URLs must use HTTPS')
    if install.binary is not None:
        _relative(install.binary, f'{name} binary')
    return install


def _profile(data, files, engines):
    if not isinstance(data, dict):
        raise CatalogError('profiles must be objects')
    profile_id = _id(data.get('id'), 'profile ID')
    engine = data.get('engine')
    if engine not in engines:
        raise CatalogError(f'profile {profile_id} uses an unknown engine')
    layout = data.get('layout', {})
    if not isinstance(layout, dict):
        raise CatalogError(f'profile {profile_id} layout must map paths to file IDs')
    for path, name in layout.items():
        _relative(path, f'{profile_id} layout path')
        if name not in files:
            raise CatalogError(f'profile {profile_id} links unknown file {name!r}')
    args = data.get('args')
    if not isinstance(args, list) or not args or any(type(arg) is not str or '\0' in arg for arg in args):
        raise CatalogError(f'profile {profile_id} needs a list of string arguments')
    for arg in args:
        for placeholder in _PLACEHOLDER.findall(arg):
            if placeholder not in PLACEHOLDERS:
                raise CatalogError(f'profile {profile_id} uses unknown placeholder {{{placeholder}}}')
    remote = data.get('remote_code', {})
    if not isinstance(remote, dict) or any(_SHA256.fullmatch(value or '') is None for value in remote.values()):
        raise CatalogError(f'profile {profile_id} must pin remote code by SHA-256')
    for path in remote:
        _relative(path, f'{profile_id} remote code path')
    env = data.get('env', {})
    if not isinstance(env, dict) or any(type(key) is not str or type(value) is not str
                                        or re.fullmatch(r'[A-Z][A-Z0-9_]{0,63}', key) is None
                                        for key, value in env.items()):
        raise CatalogError(f'profile {profile_id} has invalid environment settings')
    served = data.get('served_model')
    if type(served) is not str or 'qwen4' not in served.lower() or len(served) > 128:
        raise CatalogError(f'profile {profile_id} must serve an explicitly named Qwen4 model')
    timeout, port = data.get('ready_timeout_s', 1800), data.get('port', 18080)
    if type(timeout) is not int or not 30 <= timeout <= 7200 or type(port) is not int or not 1024 <= port <= 65535:
        raise CatalogError(f'profile {profile_id} has an invalid timeout or port')
    return Profile(profile_id, engine, served, dict(layout), tuple(args), timeout, dict(remote), dict(env), port,
                   str(data.get('description', '')))


def load_catalog(path: str | Path = DEFAULT_CATALOG) -> Catalog:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise CatalogError(f'catalog cannot be read: {error}') from None
    if not isinstance(data, dict) or data.get('schema_version') != 1:
        raise CatalogError('unsupported catalog schema')
    files = {_id(name, 'file ID'): _artifact(name, entry) for name, entry in data.get('files', {}).items()}
    engines = {}
    for name, entry in data.get('engines', {}).items():
        _id(name, 'engine ID')
        if not isinstance(entry, dict) or entry.get('platform') not in PLATFORMS:
            raise CatalogError(f'engine {name} needs platform "windows" or "wsl"')
        install = _install(name, entry.get('install'))
        for file_id in install.files:
            if file_id not in files:
                raise CatalogError(f'engine {name} installs unknown file {file_id!r}')
        for label in ('version', 'license', 'source'):
            if type(entry.get(label)) is not str or not entry[label]:
                raise CatalogError(f'engine {name} needs a {label}')
        engines[name] = Engine(name, entry['platform'], entry['version'], entry['license'], install, entry['source'])
    profiles = tuple(_profile(entry, files, engines) for entry in data.get('profiles', ()))
    if len({profile.id for profile in profiles}) != len(profiles):
        raise CatalogError('profile IDs must be unique')
    family = data.get('model_family')
    if type(family) is not str or 'qwen4' not in family.lower():
        raise CatalogError('the catalog must name its Qwen4 model family')
    return Catalog(files, engines, profiles, family)


def render_args(profile: Profile, values: dict[str, str]) -> list[str]:
    """Fill the fixed placeholders; anything else in the arguments stays literal."""
    missing = {name for arg in profile.args for name in _PLACEHOLDER.findall(arg)} - values.keys()
    if missing:
        raise CatalogError(f'missing launch values: {", ".join(sorted(missing))}')
    return [_PLACEHOLDER.sub(lambda match: values[match.group(1)], arg) for arg in profile.args]
