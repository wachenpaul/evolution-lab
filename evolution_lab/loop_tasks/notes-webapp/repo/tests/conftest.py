import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
START = '2030-01-01T00:00:00Z'


class Server:
    def __init__(self):
        self.data_dir = tempfile.mkdtemp()
        self.process = None
        self.port = None

    def start(self, now=START):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.port = probe.getsockname()[1]
        self.process = subprocess.Popen([sys.executable, '-m', 'notes', '--port', str(self.port), '--data-dir',
                                         self.data_dir, '--now', now], cwd=ROOT)
        for _ in range(100):
            try:
                socket.create_connection(('127.0.0.1', self.port), timeout=0.2).close()
                return self
            except OSError:
                time.sleep(0.05)
        raise RuntimeError('server did not start')

    def stop(self):
        self.process.terminate()
        self.process.wait(timeout=5)

    @property
    def url(self):
        return 'http://127.0.0.1:%d' % self.port

    def call(self, method, path, body=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        connection.request(method, path, body=None if body is None else json.dumps(body).encode(),
                           headers={'Content-Type': 'application/json'})
        response = connection.getresponse()
        payload = response.read()
        connection.close()
        return response.status, (json.loads(payload) if payload else None)


@pytest.fixture
def server():
    instance = Server().start()
    yield instance
    if instance.process.poll() is None:
        instance.stop()
