import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from evolution_lab.engine_bench.server import EngineServer, ServerError, pick_model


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
    def key_file(self, key):
        path = self.root / 'key.txt'
        path.write_text(key)
        return path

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

    def test_detached_launcher_is_stopped_with_its_own_stop_command(self):
        pid_file = self.root / 'server.pid'
        server = EngineServer([sys.executable, FAKE, '--port', str(self.port), '--model', MODEL, '--detach', str(pid_file)],
                              port=self.port, model='auto', log_path=self.root / 'engine.log',
                              stop_argv=[sys.executable, FAKE, '--stop', str(pid_file)])
        server.start()
        server.wait_ready(30)
        self.assertEqual(server.served_model, MODEL)
        pid = int(pid_file.read_text())
        self.assertTrue(alive(pid))
        server.stop()
        deadline = time.monotonic() + 5
        while alive(pid) and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertFalse(alive(pid))

    def test_printed_api_key_is_used_and_redacted_from_the_log(self):
        key = 'sk-unsloth-' + 'a1' * 20
        server = EngineServer([sys.executable, FAKE, '--port', str(self.port), '--model', MODEL, '--api-key-file', str(self.key_file(key))],
                              port=self.port, model=MODEL, log_path=self.root / 'engine.log',
                              api_key_pattern=r'API Key:\s+(sk-unsloth-[A-Za-z0-9_-]+)')
        server.start()
        try:
            server.wait_ready(30)
            self.assertEqual(server.api_key, key)
            self.assertIn(key, (self.root / 'engine.log').read_text())
        finally:
            server.stop()
        log = (self.root / 'engine.log').read_text()
        self.assertNotIn(key, log)
        self.assertIn('[redacted]', log)

    def test_auto_model_prefers_loaded_qwen4_entries(self):
        listing = {'data': [{'id': 'llama-3', 'loaded': True}, {'id': 'Qwen4-35B-A3B-Q8', 'loaded': False},
                            {'id': 'qwen4-35b-a3b-iq2', 'loaded': True},
                            {'id': 'qwen4-alias', 'alias_of': 'qwen4-35b-a3b-iq2'}]}
        self.assertEqual(pick_model(listing, 'auto'), 'qwen4-35b-a3b-iq2')
        self.assertEqual(pick_model({'data': [{'id': 'qwen4-x'}]}, 'auto'), 'qwen4-x')
        self.assertIsNone(pick_model({'data': [{'id': 'qwen4-x', 'loaded': False}]}, 'auto'))
        self.assertIsNone(pick_model(listing, 'qwen4-missing'))

if __name__ == '__main__':
    unittest.main()
