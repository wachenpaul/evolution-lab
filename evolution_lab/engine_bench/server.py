"""Start one engine server, wait until its weights are loaded, and stop its whole process tree.

The benchmark loads each served configuration exactly once: the runner starts
the server, runs every workload against it and stops it. Servers bind to
loopback only. Windows process trees are stopped with ``taskkill /T`` (no
administrator rights needed for the user's own processes).

Some engines start through a launcher that returns once the server runs in the
background (Strata). For those, ``stop_argv`` is the engine's own stop command;
the launcher's exit code 0 is expected, any other code is a failed start.

Some engines print a fresh API key at start (Unsloth). ``api_key_pattern``
reads it from the engine log; the key is kept in memory only and is replaced
by ``[redacted]`` in the log when the server stops.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
from typing import Callable
import urllib.error
import urllib.request


class ServerError(RuntimeError):
    """The engine exited, never became ready or could not be stopped."""


def _loopback_get(url: str, timeout: float, headers: dict[str, str] | None = None) -> bytes:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url, headers=headers or {}), timeout=timeout) as response:
        return response.read(1024 * 1024)


def pick_model(listing: dict, wanted: str) -> str | None:
    """The served model: the exact name, or with ``auto`` the first loaded Qwen4 entry."""
    entries = [item for item in listing.get('data', []) if isinstance(item, dict) and isinstance(item.get('id'), str)]
    if wanted != 'auto':
        return wanted if any(item['id'] == wanted for item in entries) else None
    candidates = [item for item in entries if 'qwen4' in item['id'].lower() and 'alias_of' not in item]
    if any('loaded' in item for item in candidates):
        candidates = [item for item in candidates if item.get('loaded') is True]
    return candidates[0]['id'] if candidates else None


class EngineServer:
    """One engine server bound to ``127.0.0.1:port``."""

    def __init__(self, argv: list[str], *, port: int, model: str, log_path: Path, cwd: Path | None = None,
                 env: dict[str, str] | None = None, stop_argv: list[str] | None = None,
                 api_key_pattern: str | None = None,
                 http_get: Callable[..., bytes] = _loopback_get, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        if not argv or any(type(part) is not str or '\0' in part for part in argv):
            raise ValueError('engine command must be a list of strings')
        if type(port) is not int or not 1024 <= port <= 65535:
            raise ValueError('engine port must be 1024–65535')
        self.argv = list(argv)
        self.stop_argv = list(stop_argv) if stop_argv else None
        self.port = port
        self.model = model
        self.log_path = Path(log_path)
        self.cwd = cwd
        self.env = env
        self._key_pattern = re.compile(api_key_pattern) if api_key_pattern else None
        self._get = http_get
        self._clock = clock
        self._sleep = sleep
        self._process: subprocess.Popen | None = None
        self._log = None
        self.api_key: str | None = None
        self.served_model: str | None = None
        self.started_at: float | None = None
        self.load_seconds: float | None = None

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.port}/v1'

    def _headers(self) -> dict[str, str]:
        return {'Authorization': f'Bearer {self.api_key}'} if self.api_key else {}

    def _popen(self, argv: list[str], stdout) -> subprocess.Popen:
        options = {}
        if os.name == 'nt':
            options['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            options['start_new_session'] = True
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT,
                                cwd=self.cwd, env=self.env, **options)

    def start(self) -> None:
        if self._process is not None:
            raise ServerError('engine is already running')
        if self._port_answers():
            raise ServerError(f'port {self.port} is already serving; stop the other server first')
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = self.log_path.open('ab')
        self.started_at = self._clock()
        self._process = self._popen(self.argv, self._log)

    def _port_answers(self) -> bool:
        try:
            self._get(f'{self.url}/models', 2)
        except urllib.error.HTTPError:
            return True
        except (OSError, urllib.error.URLError, ValueError):
            return False
        return True

    def _healthy(self) -> bool:
        """llama.cpp-style servers answer ``/health`` with 503 while loading; no endpoint means no signal."""
        try:
            self._get(f'http://127.0.0.1:{self.port}/health', 5, self._headers())
        except urllib.error.HTTPError as error:
            return error.code in (401, 404, 405)
        except (OSError, urllib.error.URLError, ValueError):
            return False
        return True

    def _read_key(self) -> None:
        if self._key_pattern is None or self.api_key is not None:
            return
        try:
            text = self.log_path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            return
        match = self._key_pattern.search(text)
        if match:
            self.api_key = match.group(1)

    def wait_ready(self, timeout: float) -> float:
        """Poll until the model is listed and healthy; return the load time in seconds."""
        if self._process is None or self.started_at is None:
            raise ServerError('engine was not started')
        deadline = self._clock() + timeout
        while self._clock() < deadline:
            code = self._process.poll()
            if code is not None and (self.stop_argv is None or code != 0):
                raise ServerError(f'engine exited with code {code} before it was ready; see {self.log_path.name}')
            self._read_key()
            if self._key_pattern is None or self.api_key is not None:
                try:
                    served = pick_model(json.loads(self._get(f'{self.url}/models', 5, self._headers())), self.model)
                    if served is not None and self._healthy():
                        self.served_model = served
                        self.load_seconds = self._clock() - self.started_at
                        return self.load_seconds
                except (OSError, urllib.error.URLError, ValueError, AttributeError):
                    pass
            self._sleep(1.0)
        raise ServerError(f'engine was not ready within {timeout:.0f} s; see {self.log_path.name}')

    def _kill_tree(self, process: subprocess.Popen, timeout: float) -> None:
        if process.poll() is not None and os.name == 'nt':
            return
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=timeout, check=False)
        else:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=min(timeout, 10))
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait(timeout=timeout)
        if os.name != 'nt':
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def stop(self, timeout: float = 120.0) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        try:
            if self.stop_argv is not None:
                stopper = self._popen(self.stop_argv, self._log)
                stopper.wait(timeout=timeout)
            self._kill_tree(process, timeout)
        except subprocess.TimeoutExpired:
            raise ServerError('engine did not stop; end it manually before the next profile') from None
        finally:
            if self._log is not None:
                self._log.close()
                self._log = None
            self._redact_log()
        deadline = self._clock() + timeout
        while self._port_answers():
            if self._clock() > deadline:
                raise ServerError(f'port {self.port} still answers after the engine stopped')
            self._sleep(1.0)

    def _redact_log(self) -> None:
        if not self.api_key:
            return
        try:
            text = self.log_path.read_bytes()
            self.log_path.write_bytes(text.replace(self.api_key.encode('utf-8'), b'[redacted]'))
        except OSError:
            pass

    def __enter__(self) -> EngineServer:
        self.start()
        return self

    def __exit__(self, *_) -> None:
        self.stop()
