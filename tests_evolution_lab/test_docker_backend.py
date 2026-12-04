import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

from evolution_lab.docker_backend import LocalDockerBackend, _run_command
from evolution_lab.sandbox import FixtureRequest, PinnedSandboxImage, prepare_fixture
from evolution_lab.sandbox_lifecycle import FixtureOutputLimit
from test_sandbox import CONTAINER_ID, IMAGE_ID, container_inspect, image_inspect


@unittest.skipUnless(os.name == 'posix', 'Docker fixture client is designed for Linux or WSL2')
class BoundedCommandTests(unittest.TestCase):
    def run_python(self, source, *, stdin=b'', max_bytes=1024, deadline=None, cancellation=None):
        return _run_command((sys.executable, '-c', source), stdin=stdin, max_bytes=max_bytes,
                            deadline=time.monotonic() + 2 if deadline is None else deadline,
                            cancellation=cancellation)

    def test_reads_stdin_and_captures_output_with_clean_environment(self):
        result = self.run_python('import os,sys; print(os.environ.get("DOCKER_CONTEXT")); '
                                 'sys.stdout.buffer.write(sys.stdin.buffer.read())', stdin=b'fixture input')
        self.assertEqual(result.status, 0)
        self.assertIn(b'fixture input', result.stdout)
        self.assertIn(b'None', result.stdout)

    def test_output_timeout_and_cancellation_are_enforced(self):
        with self.assertRaises(FixtureOutputLimit):
            self.run_python('import sys; sys.stdout.buffer.write(b"x" * 2048)', max_bytes=64)
        with self.assertRaises(TimeoutError):
            self.run_python('import time; time.sleep(2)', deadline=time.monotonic() + .15)
        cancel = threading.Event()
        timer = threading.Timer(.15, cancel.set)
        timer.start()
        try:
            with self.assertRaises(InterruptedError):
                self.run_python('import time; time.sleep(2)', cancellation=cancel)
        finally:
            timer.cancel()
            timer.join()


class DockerCommandAdapterTests(unittest.TestCase):
    def test_exact_local_identity_and_bounded_attachment(self):
        calls = []

        def fake_command(argv, **kwargs):
            from evolution_lab.docker_backend import _CommandResult

            calls.append((argv, kwargs))
            operation = argv[5:7]
            values = {
                ('image', 'inspect'): json.dumps([image_inspect()]).encode(),
                ('container', 'create'): CONTAINER_ID.encode() + b'\n',
                ('container', 'inspect'): json.dumps([container_inspect()]).encode(),
                ('container', 'start'): b'fixture worker response',
                ('container', 'rm'): CONTAINER_ID.encode() + b'\n',
                ('container', 'ls'): b'',
            }
            return _CommandResult(0, values[operation])

        with tempfile.TemporaryDirectory() as directory:
            backend = LocalDockerBackend(Path(sys.executable), Path(directory), command=fake_command)
            deadline = time.monotonic() + 10
            limits = dict(deadline=deadline, cancellation=None)
            image = PinnedSandboxImage(IMAGE_ID)
            plan = prepare_fixture(image, FixtureRequest('fixture'), backend.inspect_image(IMAGE_ID, **limits))
            identifier = backend.create(plan, **limits)
            self.assertEqual(identifier, CONTAINER_ID)
            self.assertEqual(backend.inspect(identifier, **limits)['Id'], CONTAINER_ID)
            self.assertEqual(backend.start_attached(identifier, plan.stdin, max_output_bytes=65_536, **limits),
                             b'fixture worker response')
            backend.remove(identifier, deadline=deadline)
            self.assertFalse(backend.exists(identifier, deadline=deadline))
        for argv, _ in calls:
            self.assertEqual(argv[1:3], ('--host', 'unix:///var/run/docker.sock'))
        self.assertIn('--pull=never', calls[1][0])
        self.assertEqual(calls[3][1]['stdin'], plan.stdin)
        self.assertEqual(calls[3][1]['max_bytes'], 65_536)
        self.assertTrue(all(CONTAINER_ID in argv or f'id={CONTAINER_ID}' in argv for argv, _ in calls[2:]))


if __name__ == '__main__':
    unittest.main()
