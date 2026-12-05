import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from evolution_lab.engine_bench.server import EngineServer, ServerError


FAKE = str(Path(__file__).with_name('fake_engine.py'))
MODEL = 'qwen4-35b-a3b-test'


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    with open(f'/proc/{pid}/stat') as stat:
        return stat.read().rsplit(')', 1)[1].split()[0] != 'Z'


@unittest.skipIf(os.name == 'nt', 'POSIX process-group test')
class EngineServerTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.port = free_port()

    def server(self, *extra, model=MODEL):
        return EngineServer([sys.executable, FAKE, '--port', str(self.port), '--model', MODEL, *extra],
                            port=self.port, model=model, log_path=self.root / 'engine.log')

    def test_waits_for_the_loaded_model_and_stops_the_whole_tree(self):
        child_file = self.root / 'child.pid'
        server = self.server('--load-seconds', '0.5', '--child-pid-file', str(child_file))
        server.start()
        load = server.wait_ready(30)
        self.assertGreaterEqual(load, 0.5)
        child = int(child_file.read_text())
        self.assertTrue(alive(child))
        with self.assertRaises(ServerError):
            self.server().start()
        server.stop()
        deadline = time.monotonic() + 5
        while alive(child) and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertFalse(alive(child))
        self.assertFalse(server._port_answers())

    def test_early_exit_and_wrong_model_are_reported(self):
        failing = self.server('--fail')
        failing.start()
        with self.assertRaisesRegex(ServerError, 'exited with code 4'):
            failing.wait_ready(30)
        failing.stop()
        self.assertIn('synthetic load failure', (self.root / 'engine.log').read_text())
        wrong = self.server(model='another-model')
        wrong.start()
        try:
            with self.assertRaisesRegex(ServerError, 'not ready'):
                wrong.wait_ready(2)
        finally:
            wrong.stop()

    def test_rejects_unsafe_settings(self):
        with self.assertRaises(ValueError):
            EngineServer([], port=self.port, model=MODEL, log_path=self.root / 'x.log')
        with self.assertRaises(ValueError):
            EngineServer(['x'], port=80, model=MODEL, log_path=self.root / 'x.log')

    def test_wsl_commands_run_in_their_own_session(self):
        server = EngineServer(['/opt/engine/bin/serve', '--model', 'a b'], port=self.port, model=MODEL,
                              log_path=self.root / 'x.log', wsl_distro='Ubuntu')
        command = server._command()
        self.assertEqual(command[:6], ['wsl.exe', '-d', 'Ubuntu', '--', 'setsid', 'bash'])
        self.assertIn("exec /opt/engine/bin/serve --model 'a b'", command[-1])


if __name__ == '__main__':
    unittest.main()
