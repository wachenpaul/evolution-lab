"""Bounded local Docker CLI transport for the approved fixture lifecycle.

The Linux/WSL2 operator provides the reviewed executable and a trusted empty
configuration directory. The daemon socket stays on the trusted side. Only
the fixture lifecycle uses the adapter, with exact image and container IDs.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
from threading import Event
import time

from .run_manifest import SHA256
from .sandbox import PinnedSandboxImage, SandboxError, SandboxPlan
from .sandbox_lifecycle import FixtureOutputLimit


_DOCKER_SOCKET = 'unix:///var/run/docker.sock'
_ENVIRONMENT = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
_CONTROL_OUTPUT_LIMIT = 256 * 1024


@dataclass(frozen=True, slots=True)
class _CommandResult:
    status: int
    stdout: bytes


def _remaining(deadline: float, cancellation: Event | None) -> float:
    if cancellation is not None and cancellation.is_set():
        raise InterruptedError('fixture operation cancelled')
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('fixture operation deadline elapsed')
    return remaining


def _close_pipe(selector: selectors.BaseSelector, pipe) -> None:
    selector.unregister(pipe)
    pipe.close()


def _run_command(argv: tuple[str, ...], *, stdin: bytes = b'', max_bytes: int | None,
                 deadline: float, cancellation: Event | None = None) -> _CommandResult:
    """Bound combined pipe output and cancel the subprocess client's group."""
    if os.name != 'posix':
        raise SandboxError('local fixture transport requires Linux or WSL2')
    _remaining(deadline, cancellation)
    process = subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=_ENVIRONMENT, start_new_session=True, shell=False,
    )
    try:
        assert process.stdin is not None and process.stdout is not None and process.stderr is not None
        stdout = bytearray()
        sent = total = 0
        with selectors.DefaultSelector() as selector:
            for pipe in (process.stdout, process.stderr):
                os.set_blocking(pipe.fileno(), False)
                selector.register(pipe, selectors.EVENT_READ)
            if stdin:
                os.set_blocking(process.stdin.fileno(), False)
                selector.register(process.stdin, selectors.EVENT_WRITE)
            else:
                process.stdin.close()

            while selector.get_map():
                events = selector.select(min(.025, _remaining(deadline, cancellation)))
                for key, mode in events:
                    pipe = key.fileobj
                    if mode == selectors.EVENT_WRITE:
                        try:
                            sent += os.write(pipe.fileno(), stdin[sent:])
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            sent = len(stdin)
                        if sent == len(stdin):
                            _close_pipe(selector, pipe)
                        continue

                    try:
                        chunk = os.read(pipe.fileno(), 65_536 if max_bytes is None else min(16_384, max_bytes - total + 1))
                    except BlockingIOError:
                        continue
                    if not chunk:
                        _close_pipe(selector, pipe)
                        continue
                    total += len(chunk)
                    if max_bytes is not None and total > max_bytes:
                        raise FixtureOutputLimit('fixture client output exceeds the byte limit')
                    if pipe is process.stdout:
                        stdout.extend(chunk)

        while process.poll() is None:
            try:
                process.wait(timeout=min(.025, _remaining(deadline, cancellation)))
            except subprocess.TimeoutExpired:
                continue
        _remaining(deadline, cancellation)
        return _CommandResult(process.returncode, bytes(stdout))
    except BaseException:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            raise OSError('fixture client cleanup could not be verified') from None
        raise
    finally:
        for pipe in (process.stdin, process.stdout, process.stderr):
            if pipe is not None:
                pipe.close()


def _container_id(identifier: str) -> str:
    if type(identifier) is not str or SHA256.fullmatch(identifier) is None:
        raise SandboxError('a full Docker fixture container ID is required')
    return identifier


class LocalDockerBackend:
    def __init__(self, binary: Path, config_directory: Path, *, command=_run_command):
        if not binary.is_absolute() or not binary.is_file() or not os.access(binary, os.X_OK):
            raise SandboxError('the Docker client requires an absolute approved executable path')
        if not config_directory.is_dir() or any(config_directory.iterdir()):
            raise SandboxError('the Docker client requires an empty trusted config directory')
        self._argv = (str(binary.resolve()), '--host', _DOCKER_SOCKET, '--config', str(config_directory.resolve()))
        self._command = command

    def _invoke(self, *args: str, deadline: float, cancellation: Event | None = None,
                stdin: bytes = b'', max_output_bytes: int = _CONTROL_OUTPUT_LIMIT,
                require_status: bool = True) -> bytes:
        result = self._command(self._argv + args, stdin=stdin, max_bytes=max_output_bytes,
                               deadline=deadline, cancellation=cancellation)
        if require_status and result.status:
            raise OSError('local Docker fixture operation failed')
        return result.stdout

    @staticmethod
    def _inspection(contents: bytes) -> dict:
        try:
            data = json.loads(contents)
        except (ValueError, RecursionError):
            raise SandboxError('invalid Docker inspection response') from None
        if type(data) is not list or len(data) != 1 or type(data[0]) is not dict:
            raise SandboxError('Docker inspection requires exactly one record')
        return data[0]

    def inspect_image(self, image_id: str, *, deadline: float, cancellation: Event | None) -> dict:
        pin = PinnedSandboxImage(image_id)
        payload = self._invoke('image', 'inspect', pin.image_id, deadline=deadline, cancellation=cancellation)
        return self._inspection(payload)

    def create(self, plan: SandboxPlan, *, deadline: float, cancellation: Event | None) -> str:
        if type(plan) is not SandboxPlan:
            raise SandboxError('typed immutable fixture plan required')
        payload = self._invoke(*plan.create_argv[1:], deadline=deadline, cancellation=cancellation)
        return _container_id(payload.decode('ascii').strip())

    def inspect(self, identifier: str, *, deadline: float, cancellation: Event | None) -> dict:
        payload = self._invoke('container', 'inspect', _container_id(identifier),
                               deadline=deadline, cancellation=cancellation)
        return self._inspection(payload)

    def start_attached(self, identifier: str, stdin: bytes, *, deadline: float,
                       cancellation: Event | None, max_output_bytes: int | None) -> bytes:
        if (type(stdin) is not bytes
                or max_output_bytes is not None and (type(max_output_bytes) is not int or max_output_bytes < 1)):
            raise SandboxError('fixture attachment exceeds its input or output bounds')
        return self._invoke('container', 'start', '--attach', '--interactive', _container_id(identifier),
                            deadline=deadline, cancellation=cancellation, stdin=stdin,
                            max_output_bytes=max_output_bytes, require_status=False)

    def remove(self, identifier: str, *, deadline: float) -> None:
        self._invoke('container', 'rm', '--force', _container_id(identifier), deadline=deadline)

    def exists(self, identifier: str, *, deadline: float) -> bool:
        identifier = _container_id(identifier)
        output = self._invoke('container', 'ls', '--all', '--filter', f'id={identifier}',
                              '--no-trunc', '--format', '{{.ID}}', deadline=deadline)
        records = output.splitlines()
        if records == [identifier.encode('ascii')]:
            return True
        if not records:
            return False
        raise SandboxError('Docker existence check returned an unexpected identifier')
