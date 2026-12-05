"""Docker runner for agent and evaluation containers of the adapted DGM loop.

Owner decisions (DECISIONS.md, 2026-12-05): the agent runs as an ordinary
user without capabilities and with 16 GiB of memory, no CPU, process or time
limit of its own, internet only through the egress proxy, and Qwen only
through the kernel's model socket. Each job gets its own internal network
that holds only the agent and the proxy, so candidates cannot reach each
other, the host or the home network.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import threading
import time


ROOT = Path(__file__).resolve().parents[1]
AGENT_IMAGE = 'evolution-lab/dgm-agent:2'
PROXY_IMAGE = 'evolution-lab/egress-proxy:1'
PROXY_NAME = 'evolution-lab-egress'
EGRESS_NETWORK = 'evolution-lab-egress'
PROXY_URL = 'http://egress:3128'
WORKER_USER = '10001:10001'
MEMORY = '16g'


class ContainerError(RuntimeError):
    pass


def docker(*args: str, input: bytes | None = None, timeout: float | None = None,
           check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(['docker', *args], input=input, capture_output=True, timeout=timeout)
    if check and result.returncode != 0:
        raise ContainerError(f'docker {args[0]} failed: {result.stderr.decode(errors="replace").strip()}')
    return result


def build_images() -> None:
    docker('build', '-t', AGENT_IMAGE, str(ROOT / 'sandbox' / 'dgm-agent'))
    docker('build', '-t', PROXY_IMAGE, str(ROOT / 'sandbox' / 'egress-proxy'))


def ensure_proxy() -> None:
    if docker('network', 'inspect', EGRESS_NETWORK, check=False).returncode != 0:
        docker('network', 'create', EGRESS_NETWORK)
    state = docker('inspect', '-f', '{{.State.Running}}', PROXY_NAME, check=False)
    if state.returncode == 0 and state.stdout.strip() == b'true':
        return
    docker('rm', '-f', PROXY_NAME, check=False)
    docker('run', '-d', '--name', PROXY_NAME, '--network', EGRESS_NETWORK, '--read-only', '--cap-drop', 'ALL',
           '--security-opt', 'no-new-privileges=true', '--restart', 'unless-stopped', PROXY_IMAGE)


def _hardening(name: str, network: str, user: str = WORKER_USER, memory: str = MEMORY) -> list[str]:
    uid, _, gid = user.partition(':')
    return ['--name', name, '--network', network, '--user', user, '--cap-drop', 'ALL',
            '--security-opt', 'no-new-privileges=true', '--read-only', '--memory', memory,
            '--memory-swap', memory, '--tmpfs', '/tmp:rw,exec,nosuid,nodev,mode=1777',
            '--tmpfs', f'/home/agent:rw,exec,nosuid,nodev,uid={uid},gid={gid},mode=0700']


def _verify(name: str, network: str, mounts: int, user: str = WORKER_USER) -> None:
    info = json.loads(docker('inspect', name).stdout)[0]
    host = info['HostConfig']
    problems = []
    if info['Config'].get('User') != user:
        problems.append('user')
    if host.get('Privileged') or 'ALL' not in (host.get('CapDrop') or []) or host.get('CapAdd'):
        problems.append('capabilities')
    if not host.get('ReadonlyRootfs') or 'no-new-privileges=true' not in (host.get('SecurityOpt') or []):
        problems.append('root filesystem or privileges')
    if host.get('NetworkMode') != network or host.get('PidMode') or host.get('IpcMode') not in ('private', 'shareable', ''):
        problems.append('namespaces')
    if len(info.get('Mounts') or []) != mounts or any('docker.sock' in (m.get('Source') or '') for m in info['Mounts']):
        problems.append('mounts')
    if problems:
        docker('rm', '-f', name, check=False)
        raise ContainerError(f'container {name} failed verification: {", ".join(problems)}')


def _wait(name: str, cancellation: threading.Event | None, timeout: float | None) -> int | None:
    waiter = subprocess.Popen(['docker', 'wait', name], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    started = time.monotonic()
    while waiter.poll() is None:
        if (cancellation is not None and cancellation.is_set()) or (
                timeout is not None and time.monotonic() - started > timeout):
            docker('kill', name, check=False)
            waiter.wait()
            return None
        time.sleep(.5)
    output = waiter.stdout.read().strip()
    return int(output) if output.lstrip(b'-').isdigit() else None


def run_agent(job: str, workspace: str, socket_dir: str, command: list[str], log_file: Path, *,
              user: str = WORKER_USER, cancellation: threading.Event | None = None) -> int | None:
    """Run one agent job; returns the exit code, or None when stopped."""
    name = f'evolution-lab-job-{job}'
    network = f'evolution-lab-net-{job}'
    docker('rm', '-f', name, check=False)
    docker('network', 'rm', network, check=False)
    docker('network', 'create', '--internal', network)
    try:
        docker('network', 'connect', '--alias', 'egress', network, PROXY_NAME)
        environment = []
        for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy'):
            environment += ['-e', f'{key}={PROXY_URL}']
        docker('create', *_hardening(name, network, user), *environment,
               '--mount', f'type=bind,src={workspace},dst=/work',
               '--mount', f'type=bind,src={socket_dir},dst=/run/evolution-lab',
               '-w', '/work', AGENT_IMAGE, *command)
        _verify(name, network, mounts=2, user=user)
        docker('start', name)
        code = _wait(name, cancellation, None)
        log_file.write_bytes(docker('logs', name, check=False).stdout)
        return code
    finally:
        docker('rm', '-f', name, check=False)
        docker('network', 'disconnect', '-f', network, PROXY_NAME, check=False)
        docker('network', 'rm', network, check=False)


def run_evaluation(job: str, solution_dir: str, challenge: bytes, *, timeout: float = 600) -> bytes | None:
    """Run a solution on hidden inputs in a container without network; returns stdout or None."""
    name = f'evolution-lab-eval-{job}'
    docker('rm', '-f', name, check=False)
    try:
        docker('create', '-i', *_hardening(name, 'none'), '--mount', f'type=bind,src={solution_dir},dst=/solution,readonly',
               AGENT_IMAGE, 'python', '/opt/evolution-lab/evaluate.py')
        _verify(name, 'none', mounts=1)
        try:
            result = docker('start', '-a', '-i', name, input=challenge, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            return None
        return result.stdout if result.returncode == 0 else None
    finally:
        docker('rm', '-f', name, check=False)
