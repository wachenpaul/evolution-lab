import json
import unittest
from dataclasses import FrozenInstanceError

from evolution_lab.sandbox import (
    FixtureRequest,
    PinnedSandboxImage,
    SandboxError,
    prepare_fixture,
    verify_created_container,
)


IMAGE_ID = 'sha256:' + 'a' * 64
CONTAINER_ID = 'b' * 64
ENTRYPOINT = '/usr/local/bin/evolution-lab-fixture'
ENVIRONMENT = ['PATH=/usr/local/bin:/usr/bin:/bin', 'LANG=C.UTF-8', 'HOME=/work']
TMPFS = 'rw,noexec,nosuid,nodev,mode=1777'


def image_inspect():
    return {
        'Id': IMAGE_ID, 'Os': 'linux', 'Architecture': 'amd64',
        'Config': {
            'User': '10001:10001', 'Env': list(ENVIRONMENT), 'Entrypoint': [ENTRYPOINT],
            'Cmd': ['fixture-v1'], 'WorkingDir': '/work', 'Volumes': None, 'ExposedPorts': None,
        },
    }


def container_inspect():
    return {
        'Id': CONTAINER_ID, 'Image': IMAGE_ID, 'Path': ENTRYPOINT, 'Args': ['fixture-v1'],
        'State': {'Status': 'created', 'Running': False, 'Pid': 0},
        'Config': {
            **image_inspect()['Config'], 'Image': IMAGE_ID, 'Hostname': 'evolution-lab-fixture',
            'OpenStdin': True, 'Tty': False, 'Healthcheck': {'Test': ['NONE']}, 'StopTimeout': 2,
        },
        'HostConfig': {
            'Privileged': False, 'ReadonlyRootfs': True, 'NetworkMode': 'none',
            'CapDrop': ['ALL'], 'CapAdd': None, 'SecurityOpt': ['no-new-privileges=true'],
            'IpcMode': 'private', 'CgroupnsMode': 'private', 'PidMode': '', 'UTSMode': '', 'UsernsMode': '',
            'Runtime': 'runc', 'Tmpfs': {'/work': TMPFS}, 'Init': False,
            'NanoCpus': 1_000_000_000, 'Memory': 16 * 1024**3, 'MemorySwap': 16 * 1024**3,
            'PidsLimit': 64, 'ShmSize': 16 * 1024**3, 'AutoRemove': False, 'PublishAllPorts': False,
            'LogConfig': {'Type': 'none', 'Config': {}},
            'RestartPolicy': {'Name': 'no', 'MaximumRetryCount': 0},
            'MaskedPaths': ['/proc/kcore', '/proc/keys', '/proc/timer_list', '/sys/firmware'],
            'ReadonlyPaths': ['/proc/sys', '/proc/sysrq-trigger'],
            'Binds': None, 'Devices': [], 'DeviceRequests': None, 'PortBindings': {},
        },
        'Mounts': [], 'NetworkSettings': {'Networks': {'none': {}}, 'Ports': {}},
    }


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.image = PinnedSandboxImage(IMAGE_ID)
        self.request = FixtureRequest('record.case', (('count', 3), ('enabled', True), ('title', 'München')))
        self.plan = prepare_fixture(self.image, self.request, image_inspect())

    def test_create_command_has_fixed_policy_and_fixture_uses_only_stdin(self):
        argv = self.plan.create_argv
        self.assertEqual(argv[:3], ('docker', 'container', 'create'))
        self.assertEqual(argv[-2:], (IMAGE_ID, 'fixture-v1'))
        self.assertIn('--pull=never', argv)
        self.assertIn('--platform=linux/amd64', argv)
        self.assertIn('--network=none', argv)
        self.assertIn('--read-only', argv)
        self.assertIn('--user=10001:10001', argv)
        self.assertIn('--cap-drop=ALL', argv)
        self.assertIn('--security-opt=no-new-privileges=true', argv)
        self.assertIn('--tmpfs=/work:' + TMPFS, argv)
        self.assertNotIn('--privileged', argv)
        self.assertNotIn('--mount', argv)
        self.assertNotIn('--volume', argv)
        self.assertTrue(all(word != 'record.case' and 'München' not in word for word in argv))
        self.assertEqual(json.loads(self.plan.stdin), {
            'schema_version': 1, 'case_id': 'record.case',
            'inputs': {'count': 3, 'enabled': True, 'title': 'München'},
        })
        self.assertEqual(self.plan.wall_seconds, 30)
        self.assertIsNone(self.plan.max_output_bytes)
        with self.assertRaises(FrozenInstanceError):
            self.plan.image = PinnedSandboxImage('sha256:' + 'c' * 64)

    def test_rejects_malformed_pins_and_out_of_contract_requests(self):
        for value in (None, 'latest', 'repo/image:1', 'sha256:' + 'A' * 64, 'sha256:' + '0' * 63):
            with self.subTest(value=value), self.assertRaises(SandboxError):
                PinnedSandboxImage(value)
        requests = [
            ('../file', ()), ('x', [('mutable', 1)]), ('x', (('bad', {}),)),
            ('x', (('bad', 1.5),)), ('x', (('bad/path', 1),)),
            ('x', (('field', 1), ('field', 2))), ('x', (('big', 2**53),)),
            ('x', (('surrogate', '\ud800'),)),
        ]
        for identifier, inputs in requests:
            with self.subTest(identifier=identifier, input_type=type(inputs)), self.assertRaises(SandboxError):
                FixtureRequest(identifier, inputs)
        self.assertGreater(len(FixtureRequest('x', (('large', 'a' * 1_000_000),)).stdin), 1_000_000)

    def test_image_metadata_checks_pin_and_rejects_extra_fixture_authority(self):
        instances = []
        for key, value in (('Id', 'sha256:' + 'c' * 64), ('Os', 'windows'), ('Architecture', 'arm64')):
            instances.append(image_inspect() | {key: value})
        for key, value in (
            ('User', '0'), ('Entrypoint', ['/bin/sh']), ('Cmd', ['different']),
            ('Env', ENVIRONMENT + ['UNAPPROVED=some-value']), ('Volumes', {'/protected': {}}),
            ('Healthcheck', {'Test': ['CMD', 'unreviewed']}), ('OnBuild', ['unreviewed']),
        ):
            inspected = image_inspect()
            inspected['Config'][key] = value
            instances.append(inspected)
        for inspected in instances:
            with self.subTest(properties=sorted(inspected)), self.assertRaises(SandboxError) as error:
                prepare_fixture(self.image, self.request, inspected)
            self.assertNotIn('some-value', str(error.exception))

    def test_accepts_created_container_and_daemon_tmpfs_mount_view(self):
        inspected = container_inspect()
        self.assertEqual(verify_created_container(self.plan, inspected, created_id=CONTAINER_ID), CONTAINER_ID)
        inspected['Mounts'] = [{'Type': 'tmpfs', 'Destination': '/work', 'Source': '', 'RW': True}]
        self.assertEqual(verify_created_container(self.plan, inspected, created_id=CONTAINER_ID), CONTAINER_ID)
        with self.assertRaises(SandboxError):
            verify_created_container(self.plan, inspected, created_id='b' * 12)

    def test_rejects_container_started_or_different_from_the_pinned_create_request(self):
        mutations = (
            ('Id', 'c' * 64), ('Image', 'sha256:' + 'c' * 64), ('Path', '/bin/sh'), ('Args', []),
            ('State', {'Status': 'running', 'Running': True, 'Pid': 123}),
            ('Mounts', [{'Type': 'bind', 'Destination': '/work', 'Source': '/private', 'RW': True}]),
            ('NetworkSettings', {'Networks': {'bridge': {}}}),
            ('NetworkSettings', {'Networks': {'none': {'IPAddress': '10.0.0.1'}}}),
        )
        for key, value in mutations:
            with self.subTest(key=key), self.assertRaises(SandboxError):
                verify_created_container(self.plan, container_inspect() | {key: value}, created_id=CONTAINER_ID)

    def test_rejects_daemon_reported_extra_privileges_unbounded_resources_and_env(self):
        host_changes = (
            ('Privileged', True), ('ReadonlyRootfs', False), ('SecurityOpt', ['seccomp=unconfined']),
            ('CapAdd', ['SYS_ADMIN']), ('CapDrop', []), ('NetworkMode', 'host'),
            ('CgroupnsMode', 'host'), ('IpcMode', 'host'), ('PidMode', 'host'), ('UTSMode', 'host'),
            ('UsernsMode', 'host'), ('Runtime', 'other'), ('Binds', ['/private:/work']),
            ('Mounts', [{'Type': 'bind'}]), ('VolumesFrom', ['different']), ('Devices', [{}]),
            ('DeviceRequests', [{}]), ('PortBindings', {'80/tcp': [{}]}), ('Dns', ['192.0.2.1']),
            ('NanoCpus', 0), ('Memory', 0), ('MemorySwap', -1), ('PidsLimit', -1),
            ('Tmpfs', {'/work': 'rw,exec'}), ('ShmSize', 0), ('PublishAllPorts', True),
            ('LogConfig', {'Type': 'json-file', 'Config': {}}), ('Init', True), ('AutoRemove', True),
            ('RestartPolicy', {'Name': 'always', 'MaximumRetryCount': 0}),
            ('MaskedPaths', []), ('ReadonlyPaths', ['/proc/sys']),
        )
        config_changes = (
            ('User', '0'), ('Env', ENVIRONMENT + ['SECRET=example']), ('Tty', True),
            ('Healthcheck', {'Test': ['CMD', 'different']}), ('Volumes', {'/work': {}}),
        )
        for section, changes in (('HostConfig', host_changes), ('Config', config_changes)):
            for key, value in changes:
                inspected = container_inspect()
                inspected[section][key] = value
                with self.subTest(section=section, key=key), self.assertRaises(SandboxError) as error:
                    verify_created_container(self.plan, inspected, created_id=CONTAINER_ID)
                self.assertNotIn('SECRET=example', str(error.exception))

    def test_rejects_missing_or_malformed_inspect_metadata(self):
        inspected = container_inspect()
        del inspected['HostConfig']['Privileged']
        for candidate in (None, [], {}, inspected, container_inspect() | {'Config': []}):
            with self.subTest(inspect_type=type(candidate)), self.assertRaises(SandboxError):
                verify_created_container(self.plan, candidate, created_id=CONTAINER_ID)
