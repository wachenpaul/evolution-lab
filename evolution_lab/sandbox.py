"""Offline Docker create policy and inspect checks for a trusted fixture worker.

A supervisor must independently approve the local image and host, pass actual
daemon inspect data, and own admission, bounded I/O, deadlines and cleanup.
This module computes data and validates metadata. It has no execution backend.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import ClassVar

from .evaluation import Scalar
from .run_manifest import MAX_SAFE_INTEGER, SHA256


class SandboxError(ValueError):
    """The request or observed Docker configuration violates the fixture policy."""


_FIXTURE_NAME = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}')
CODING_SOURCE_LABEL = 'org.evolution-lab.coding-source-sha256'
_INPUT_BYTES = 16_384
_ENTRYPOINT = '/usr/local/bin/evolution-lab-fixture'
_WORKDIR = '/work'
_USER = '10001:10001'
_HOSTNAME = 'evolution-lab-fixture'
_MODE = 'fixture-v1'
_ENV = ('PATH=/usr/local/bin:/usr/bin:/bin', 'LANG=C.UTF-8', f'HOME={_WORKDIR}')
_TMPFS = 'rw,noexec,nosuid,nodev,size=16777216,mode=1777'
_CPUS = 1
_MEMORY = 268_435_456
_SHM = 8_388_608
_PIDS = 64
_STOP_TIMEOUT = 2
_SECURITY = 'no-new-privileges=true'
_MASKED_PATHS = frozenset({'/proc/kcore', '/proc/keys', '/proc/timer_list', '/sys/firmware'})
_READ_ONLY_PATHS = frozenset({'/proc/sys', '/proc/sysrq-trigger'})


@dataclass(frozen=True, slots=True)
class PinnedSandboxImage:
    """Full local Docker image ID, which is the SHA-256 of its image config."""

    image_id: str

    def __post_init__(self) -> None:
        value = self.image_id
        if type(value) is not str or not value.startswith('sha256:') or not SHA256.fullmatch(value[7:]):
            raise SandboxError('fixture worker requires a full local Docker image ID')


@dataclass(frozen=True, slots=True)
class FixtureRequest:
    """A fixture identifier and bounded scalar data for the reviewed entrypoint."""

    case_id: str
    inputs: tuple[tuple[str, Scalar], ...] = field(default=(), repr=False)
    stdin: bytes = field(init=False, repr=False)
    coding_source_sha256: str | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        if type(self.case_id) is not str or not _FIXTURE_NAME.fullmatch(self.case_id):
            raise SandboxError('invalid fixture case ID')
        if type(self.inputs) is not tuple or len(self.inputs) > 32:
            raise SandboxError('fixture inputs require an immutable scalar list')
        if self.coding_source_sha256 is not None and (type(self.coding_source_sha256) is not str
                                                      or not SHA256.fullmatch(self.coding_source_sha256)):
            raise SandboxError('invalid coding source digest')
        members = {}
        for item in self.inputs:
            if type(item) is not tuple or len(item) != 2:
                raise SandboxError('invalid fixture input pair')
            name, value = item
            if type(name) is not str or not _FIXTURE_NAME.fullmatch(name) or name in members:
                raise SandboxError('invalid or duplicate fixture input name')
            kind = type(value)
            if (value is not None and kind not in (bool, int, str)
                or kind is int and abs(value) > MAX_SAFE_INTEGER
                or kind is str and len(value) > _INPUT_BYTES):
                raise SandboxError('invalid fixture input value')
            members[name] = value
        try:
            payload = json.dumps({'schema_version': 1, 'case_id': self.case_id, 'inputs': members},
                                 ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8') + b'\n'
        except UnicodeEncodeError:
            raise SandboxError('fixture input must encode as UTF-8') from None
        if len(payload) > _INPUT_BYTES:
            raise SandboxError('fixture input exceeds the byte limit')
        object.__setattr__(self, 'stdin', payload)


_WORKSPACE_SOURCE = re.compile(r'/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+')
_WORKER_USER = re.compile(r'([1-9][0-9]{0,9}):([1-9][0-9]{0,9})')


@dataclass(frozen=True, slots=True)
class WorkspaceMount:
    """A supervisor-created host directory that becomes the worker's /work.

    The supervisor creates the directory on a verified dedicated filesystem and
    owns its lifecycle. The worker runs as the given non-root user, which owns
    the directory, so the host can read every file the worker leaves behind.
    """

    source: str
    user: str = _USER

    def __post_init__(self) -> None:
        if (type(self.source) is not str or len(self.source) > 1024 or _WORKSPACE_SOURCE.fullmatch(self.source) is None
                or any(part in ('.', '..') for part in self.source.split('/'))):
            raise SandboxError('workspace mount requires a normalized absolute host path')
        if type(self.user) is not str or _WORKER_USER.fullmatch(self.user) is None:
            raise SandboxError('workspace worker requires an explicit non-root uid:gid')


@dataclass(frozen=True, slots=True)
class SandboxPlan:
    image: PinnedSandboxImage
    request: FixtureRequest = field(repr=False)
    workspace: WorkspaceMount | None = None
    wall_seconds: ClassVar[int] = 30
    max_output_bytes: ClassVar[int] = 65_536

    def __post_init__(self) -> None:
        if type(self.image) is not PinnedSandboxImage or type(self.request) is not FixtureRequest:
            raise SandboxError('fixture plan requires a pinned image and data-only request')
        if self.workspace is not None and type(self.workspace) is not WorkspaceMount:
            raise SandboxError('fixture plan requires a typed workspace mount')

    @property
    def user(self) -> str:
        return _USER if self.workspace is None else self.workspace.user

    @property
    def _work_argument(self) -> str:
        if self.workspace is None:
            return f'--tmpfs={_WORKDIR}:{_TMPFS}'
        return f'--mount=type=bind,source={self.workspace.source},target={_WORKDIR},bind-propagation=rprivate'

    @property
    def stdin(self) -> bytes:
        return self.request.stdin

    @property
    def create_argv(self) -> tuple[str, ...]:
        return (
            'docker', 'container', 'create', '--pull=never', '--platform=linux/amd64', '--interactive',
            '--network=none', '--read-only', f'--user={self.user}', '--cap-drop=ALL', f'--security-opt={_SECURITY}',
            '--ipc=private', '--cgroupns=private', '--runtime=runc', '--init=false',
            self._work_argument, f'--cpus={_CPUS}', f'--memory={_MEMORY}', f'--memory-swap={_MEMORY}',
            f'--pids-limit={_PIDS}', f'--shm-size={_SHM}', '--log-driver=none', '--restart=no', '--no-healthcheck',
            f'--stop-timeout={_STOP_TIMEOUT}', f'--hostname={_HOSTNAME}', f'--workdir={_WORKDIR}',
            *(f'--env={variable}' for variable in _ENV), f'--entrypoint={_ENTRYPOINT}', self.image.image_id, _MODE,
        )


def _section(data: object, name: str) -> dict:
    if type(data) is not dict:
        raise SandboxError(f'missing or invalid inspect section {name}')
    return data


def _expect(data: dict, **expected: object) -> None:
    for name, value in expected.items():
        actual = data.get(name)
        if type(actual) is not type(value) or actual != value:
            raise SandboxError(f'inspect policy mismatch for {name}')


def _require_empty(data: dict, *names: str) -> None:
    for name in names:
        actual = data.get(name)
        if actual is not None and (type(actual) not in (list, dict) or actual):
            raise SandboxError(f'unexpected inspect capability {name}')


def _require_paths(data: dict, name: str, required: frozenset[str]) -> None:
    actual = data.get(name)
    if type(actual) is not list or any(type(path) is not str for path in actual) or not required.issubset(actual):
        raise SandboxError(f'inspect policy mismatch for {name}')


def _verify_config(config: dict, user: str = _USER) -> None:
    _expect(config, User=user, WorkingDir=_WORKDIR, Entrypoint=[_ENTRYPOINT], Cmd=[_MODE])
    environment = config.get('Env')
    if (type(environment) is not list or len(environment) != len(_ENV)
        or any(type(value) is not str for value in environment) or set(environment) != set(_ENV)):
        raise SandboxError('inspect environment does not match the fixed fixture environment')
    _require_empty(config, 'Volumes', 'ExposedPorts', 'OnBuild')


def prepare_fixture(image: PinnedSandboxImage, request: FixtureRequest, inspected_image: object, *,
                    workspace: WorkspaceMount | None = None) -> SandboxPlan:
    """Check trusted local image inspect data before planning container creation."""
    plan = SandboxPlan(image, request, workspace)
    inspection = _section(inspected_image, 'image')
    _expect(inspection, Id=image.image_id, Os='linux', Architecture='amd64')
    config = _section(inspection.get('Config'), 'image config')
    _verify_config(config)
    if request.coding_source_sha256 is not None:
        labels = config.get('Labels')
        if type(labels) is not dict or labels.get(CODING_SOURCE_LABEL) != request.coding_source_sha256:
            raise SandboxError('coding image source digest differs from its reviewed manifest')
    if config.get('Healthcheck') not in (None, {'Test': ['NONE']}):
        raise SandboxError('fixture image has an active health check')
    return plan


def _verify_mounts(mounts: object, workspace: WorkspaceMount | None) -> None:
    if type(mounts) is not list or len(mounts) > 1:
        raise SandboxError('unexpected container mounts')
    if workspace is not None:
        if len(mounts) != 1:
            raise SandboxError('workspace container requires exactly its bind mount')
        _expect(_section(mounts[0], 'mount'), Type='bind', Source=workspace.source, Destination=_WORKDIR,
                RW=True, Propagation='rprivate')
    elif mounts:
        _expect(_section(mounts[0], 'mount'), Type='tmpfs', Destination=_WORKDIR, Source='', RW=True)


def _verify_host_workspace(host: dict, workspace: WorkspaceMount | None) -> None:
    if workspace is None:
        _expect(host, Tmpfs={_WORKDIR: _TMPFS})
        _require_empty(host, 'Mounts')
        return
    _require_empty(host, 'Tmpfs')
    declared = host.get('Mounts')
    if type(declared) is not list or len(declared) != 1:
        raise SandboxError('workspace container requires exactly one declared mount')
    mount = _section(declared[0], 'declared mount')
    if set(mount) - {'Type', 'Source', 'Target', 'BindOptions', 'ReadOnly', 'Consistency'}:
        raise SandboxError('workspace mount has unexpected options')
    _expect(mount, Type='bind', Source=workspace.source, Target=_WORKDIR)
    if mount.get('ReadOnly', False) is not False or mount.get('Consistency', '') not in ('', 'default'):
        raise SandboxError('workspace mount has an altered access mode')
    options = _section(mount.get('BindOptions'), 'bind options')
    if options != {'Propagation': 'rprivate'}:
        raise SandboxError('workspace mount has unexpected bind options')


def _verify_network(network: dict) -> None:
    _require_empty(network, 'Ports')
    fields = ('Bridge', 'Gateway', 'IPAddress', 'IPv6Gateway', 'GlobalIPv6Address')
    if any(network.get(field) not in (None, '') for field in fields):
        raise SandboxError('container has a network address')
    attached = _section(network.get('Networks'), 'attached networks')
    if attached.keys() - {'none'}:
        raise SandboxError('unexpected attached container network')
    if attached:
        endpoint = _section(attached['none'], 'none network')
        if any(endpoint.get(field) not in (None, '') for field in fields):
            raise SandboxError('container has a network endpoint address')


def verify_created_container(plan: SandboxPlan, inspected_container: object, *, created_id: str) -> str:
    """Bind trusted pre-start inspection to the full ID returned by create."""
    if type(plan) is not SandboxPlan:
        raise SandboxError('expected an immutable fixture plan')
    inspection = _section(inspected_container, 'container')
    if type(created_id) is not str or not SHA256.fullmatch(created_id):
        raise SandboxError('create requires a full container ID')
    _expect(inspection, Id=created_id, Image=plan.image.image_id, Path=_ENTRYPOINT, Args=[_MODE])
    _expect(_section(inspection.get('State'), 'state'), Status='created', Running=False, Pid=0)
    config = _section(inspection.get('Config'), 'config')
    _verify_config(config, plan.user)
    _expect(config, Image=plan.image.image_id, Hostname=_HOSTNAME, OpenStdin=True, Tty=False,
            Healthcheck={'Test': ['NONE']}, StopTimeout=_STOP_TIMEOUT)
    host = _section(inspection.get('HostConfig'), 'host config')
    _expect(host, Privileged=False, ReadonlyRootfs=True, NetworkMode='none', CapDrop=['ALL'], SecurityOpt=[_SECURITY],
            IpcMode='private', CgroupnsMode='private', PidMode='', UTSMode='', UsernsMode='', Runtime='runc', Init=False,
            NanoCpus=_CPUS * 1_000_000_000, Memory=_MEMORY, MemorySwap=_MEMORY,
            PidsLimit=_PIDS, ShmSize=_SHM, AutoRemove=False, PublishAllPorts=False)
    _expect(_section(host.get('LogConfig'), 'logging'), Type='none', Config={})
    _expect(_section(host.get('RestartPolicy'), 'restart policy'), Name='no', MaximumRetryCount=0)
    _require_paths(host, 'MaskedPaths', _MASKED_PATHS)
    _require_paths(host, 'ReadonlyPaths', _READ_ONLY_PATHS)
    if host.get('OomKillDisable') is not None and host['OomKillDisable'] is not False:
        raise SandboxError('container has an altered memory policy')
    _verify_host_workspace(host, plan.workspace)
    _require_empty(host, 'CapAdd', 'Binds', 'VolumesFrom', 'Devices', 'DeviceCgroupRules', 'DeviceRequests',
                   'GroupAdd', 'Links', 'PortBindings', 'Sysctls', 'ExtraHosts', 'Dns', 'DnsOptions', 'DnsSearch')
    _verify_mounts(inspection.get('Mounts'), plan.workspace)
    _verify_network(_section(inspection.get('NetworkSettings'), 'network settings'))
    return created_id
