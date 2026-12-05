import json
from pathlib import Path
import socket
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='session')
def dev_site():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, str(ROOT / 'site' / 'server.py'), '--port', str(port),
                             '--config', str(ROOT / 'site' / 'config.json')], stdout=subprocess.PIPE)
    assert proc.stdout.readline().startswith(b'READY')
    yield f'http://127.0.0.1:{port}'
    proc.terminate()
