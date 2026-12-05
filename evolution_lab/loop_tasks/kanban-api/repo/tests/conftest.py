import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import http.client

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOW = '2030-01-01T00:00:00Z'


class Client:
    def __init__(self, port):
        self.port = port
        self.token = None

    def call(self, method, path, body=None, headers=None, now=NOW):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        sent = {'X-Test-Now': now, **(headers or {})}
        if self.token:
            sent['Authorization'] = 'Bearer ' + self.token
        data = None if body is None else json.dumps(body).encode()
        connection.request(method, path, body=data, headers=sent)
        response = connection.getresponse()
        payload = response.read()
        result = (response.status, {k.lower(): v for k, v in response.getheaders()},
                  json.loads(payload) if payload else None)
        connection.close()
        return result

    def signup(self, name):
        assert self.call('POST', '/register', {'username': name, 'password': 'password-' + name})[0] == 201
        status, _, body = self.call('POST', '/login', {'username': name, 'password': 'password-' + name})
        assert status == 200
        self.token = body['token']


class Server:
    def __init__(self):
        self.data_dir = tempfile.mkdtemp()
        self.process = None

    def start(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        self.process = subprocess.Popen([sys.executable, '-m', 'kanban', '--port', str(port), '--data-dir', self.data_dir],
                                        cwd=ROOT)
        for _ in range(100):
            try:
                socket.create_connection(('127.0.0.1', port), timeout=0.2).close()
                return Client(port)
            except OSError:
                time.sleep(0.05)
        raise RuntimeError('server did not start')

    def stop(self):
        self.process.terminate()
        self.process.wait(timeout=5)


@pytest.fixture
def server():
    instance = Server()
    yield instance
    if instance.process:
        instance.stop()


@pytest.fixture
def api(server):
    return server.start()
