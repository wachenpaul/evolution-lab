"""Start one engine server, wait until its weights are loaded, and stop its whole process tree.

The benchmark loads each served configuration exactly once: the runner starts
the server, runs every workload against it and stops it. Servers bind to
loopback only. Windows processes are stopped with ``taskkill /T`` (no
administrator rights needed for the user's own processes). WSL2 servers run in
their own Linux session and are stopped through that session's process group,
because ending ``wsl.exe`` alone leaves the Linux processes running.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import time
from typing import Callable
import urllib.error
import urllib.request


class ServerError(RuntimeError):
    """The engine exited, never became ready or could not be stopped."""


def _loopback_get(url: str, timeout: float) -> bytes:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=timeout) as response:
        return response.read(1024 * 1024)


class EngineServer:
    """One running engine process bound to ``127.0.0.1:port``."""

    def __init__(self, argv: list[str], *, port: int, model: str, log_path: Path, cwd: Path | None = None,
                 env: dict[str, str] | None = None, wsl_distro: str | None = None,
                 http_get: Callable[[str, float], bytes] = _loopback_get, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        if not argv or any(type(part) is not str or '\0' in part for part in argv):
            raise ValueError('engine command must be a list of strings')
        if type(port) is not int or not 1024 <= port <= 65535:
            raise ValueError('engine port must be 1024–65535')
        self.argv = list(argv)
        self.port = port
        self.model = model
        self.log_path = Path(log_path)
        self.cwd = cwd
        self.env = env
        self.wsl_distro = wsl_distro
        self._get = http_get
        self._clock = clock
        self._sleep = sleep
        self._process: subprocess.Popen | None = None
        self._log = None
        self._pid_file: str | None = None
        self.started_at: float | None = None
        self.load_seconds: float | None = None

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.port}/v1'

    def _command(self) -> list[str]:
        if self.wsl_distro is None:
            return self.argv
        # Run in a new Linux session and record its ID, so stop() can end every process in it.
        self._pid_file = f'/tmp/evolution-lab-engine-{self.port}.pid'
        script = f'echo $$ > {self._pid_file}; exec {shlex.join(self.argv)}'
        return ['wsl.exe', '-d', self.wsl_distro, '--', 'setsid', 'bash', '-c', script]

    def start(self) -> None:
        if self._process is not None:
            raise ServerError('engine is already running')
        if self._port_answers():
            raise ServerError(f'port {self.port} is already serving; stop the other server first')
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = self.log_path.open('ab')
        options = {}
        if os.name == 'nt':
            options['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            options['start_new_session'] = True
        self.started_at = self._clock()
        self._process = subprocess.Popen(self._command(), stdin=subprocess.DEVNULL, stdout=self._log,
                                         stderr=subprocess.STDOUT, cwd=self.cwd, env=self.env, **options)

    def _port_answers(self) -> bool:
        try:
            self._get(f'{self.url}/models', 2)
        except (OSError, urllib.error.URLError, ValueError):
            return False
        return True

    def wait_ready(self, timeout: float) -> float:
        """Poll ``/v1/models`` until the served model is listed; return the load time in seconds."""
        if self._process is None or self.started_at is None:
            raise ServerError('engine was not started')
        deadline = self._clock() + timeout
        while self._clock() < deadline:
            code = self._process.poll()
            if code is not None:
                raise ServerError(f'engine exited with code {code} before it was ready; see {self.log_path.name}')
            try:
                listed = json.loads(self._get(f'{self.url}/models', 5))
                names = {item.get('id') for item in listed.get('data', []) if isinstance(item, dict)}
                if self.model in names:
                    self.load_seconds = self._clock() - self.started_at
                    return self.load_seconds
            except (OSError, urllib.error.URLError, ValueError, AttributeError):
                pass
            self._sleep(1.0)
        raise ServerError(f'engine was not ready within {timeout:.0f} s; see {self.log_path.name}')

    def stop(self, timeout: float = 60.0) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        try:
            if self.wsl_distro is not None and self._pid_file is not None:
                subprocess.run(['wsl.exe', '-d', self.wsl_distro, '--', 'bash', '-c',
                                f'test -f {self._pid_file} && kill -TERM -- -$(cat {self._pid_file}); '
                                f'sleep 5; test -f {self._pid_file} && kill -KILL -- -$(cat {self._pid_file}); '
                                f'rm -f {self._pid_file}; true'],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, check=False)
            elif os.name == 'nt':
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
            if os.name != 'nt' and self.wsl_distro is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        except subprocess.TimeoutExpired:
            raise ServerError('engine did not stop; end it manually before the next profile') from None
        finally:
            if self._log is not None:
                self._log.close()
                self._log = None
        deadline = self._clock() + timeout
        while self._port_answers():
            if self._clock() > deadline:
                raise ServerError(f'port {self.port} still answers after the engine stopped')
            self._sleep(1.0)

    def __enter__(self) -> EngineServer:
        self.start()
        return self

    def __exit__(self, *_) -> None:
        self.stop()

