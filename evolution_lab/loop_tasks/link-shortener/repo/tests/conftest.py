import http.client
import json
import os
import socket
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADMIN = 'admin-token-for-tests'


class Service:
    def __init__(self, data_dir, extra=()):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.port = probe.getsockname()[1]
        self.process = subprocess.Popen(
            [sys.executable, '-m', 'shortener', '--port', str(self.port), '--data-dir', str(data_dir),
             '--admin-token', ADMIN, *extra], cwd=ROOT)
        for _ in range(100):
            try:
                socket.create_connection(('127.0.0.1', self.port), timeout=0.2).close()
                return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError('service did not start')

    def call(self, method, path, body=None, token=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        sent = dict(headers or {})
        if token:
            sent['Authorization'] = 'Bearer ' + token
        data = json.dumps(body).encode() if body is not None else None
        if data:
            sent['Content-Type'] = 'application/json'
        connection.request(method, path, body=data, headers=sent)
        response = connection.getresponse()
        payload = response.read()
        connection.close()
        parsed = json.loads(payload) if payload and response.getheader('Content-Type', '').startswith('application/json') else payload
        return response.status, {k.lower(): v for k, v in response.getheaders()}, parsed

    def stop(self):
        self.process.terminate()
        self.process.wait(timeout=5)


@pytest.fixture
def service(tmp_path):
    instance = Service(tmp_path / 'data')
    yield instance
    instance.stop()


@pytest.fixture
def limited(tmp_path):
    instance = Service(tmp_path / 'data', ['--rate-limit', '3', '--rate-window', '60'])
    yield instance
    instance.stop()
