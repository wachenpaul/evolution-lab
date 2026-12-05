import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys

BOOT = ("import sys,json;d=json.loads(sys.stdin.buffer.readline());g={'__name__':'hidden_server'};"
        "exec(compile(d['code'],'server.py','exec'),g);g['main'](d['config'])")


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def start_server(code, config):
    config = dict(config, port=free_port())
    proc = subprocess.Popen([sys.executable, '-I', '-c', BOOT], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    proc.stdin.write(json.dumps({'code': code, 'config': config}).encode() + b'\n')
    proc.stdin.close()
    if not proc.stdout.readline().startswith(b'READY'):
        raise RuntimeError('hidden server did not start')
    return proc, config['port']


def stop(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def run(case, repo, assets):
    payload = json.loads(assets[case['variant']])
    server_proc, port = start_server(assets['server.py'].decode(), payload['config'])
    tmp = Path(os.environ['TMPDIR'])
    (tmp / 'criteria.json').write_text(json.dumps(payload['input'], ensure_ascii=False), encoding='utf-8')
    out = tmp / 'audit.json'
    env = {k: v for k, v in os.environ.items() if k in ('PATH', 'HOME', 'TMPDIR', 'LANG', 'LC_ALL', 'PLAYWRIGHT_BROWSERS_PATH')}
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    obs = {'timed_out': False}
    cand = subprocess.Popen([sys.executable, 'audit.py', '--base-url', f'http://127.0.0.1:{port}', '--criteria', str(tmp / 'criteria.json'),
                             '--out', str(out)], cwd=repo, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        text, _ = cand.communicate(timeout=float(case.get('script_timeout', 140)))
        obs['exit_code'] = cand.returncode
        obs['stderr'] = text.decode('utf-8', 'replace')[-400:]
    except subprocess.TimeoutExpired:
        obs['timed_out'] = True
    finally:
        stop(cand)
        stop(server_proc)
    obs['output'] = None
    if out.is_file():
        try:
            obs['output'] = json.loads(out.read_text(encoding='utf-8'))
        except ValueError:
            obs['problem'] = 'invalid JSON in output file'
    return obs
