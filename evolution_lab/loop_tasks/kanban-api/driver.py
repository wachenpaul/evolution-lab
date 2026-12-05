"""Runs one scenario against the candidate kanban app and returns the observed responses."""
import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time

KEEP = ('etag', 'location', 'www-authenticate', 'allow', 'content-type')


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class App:
    def __init__(self, repo, data_dir):
        self.repo, self.data_dir, self.process, self.port = repo, data_dir, None, None

    def start(self):
        self.port = free_port()
        self.process = subprocess.Popen(
            [sys.executable, '-m', 'kanban', '--port', str(self.port), '--data-dir', self.data_dir],
            cwd=self.repo, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        deadline = time.time() + 10
        while time.time() < deadline:
            if self.process.poll() is not None:
                return 'exited with code %s' % self.process.returncode
            try:
                socket.create_connection(('127.0.0.1', self.port), timeout=0.2).close()
                return None
            except OSError:
                time.sleep(0.05)
        return 'not listening within 10 seconds'

    def stop(self, mode='term'):
        if self.process is None:
            return
        try:
            os.killpg(self.process.pid, signal.SIGTERM if mode == 'term' else signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait()
        self.process = None


def request(app, step, tokens):
    headers = {'X-Test-Now': step['now']}
    if step.get('auth') is not None:
        headers['Authorization'] = 'Bearer ' + tokens.get(step['auth'], 'no-token-saved')
    if step.get('auth_raw') is not None:
        def fill(match):
            token = tokens.get(match.group(2), 'no-token-saved')
            return token if match.group(1) == 'tok' else token.upper() if match.group(1) == 'TOK' else token[:-1]
        headers['Authorization'] = re.sub(r'\{(tok|TOK|tok-1):(\w+)\}', fill, step['auth_raw'])
    headers.update(step.get('headers', {}))
    data = None
    if 'json' in step:
        data = json.dumps(step['json']).encode()
        headers['Content-Type'] = 'application/json'
    elif 'raw' in step:
        data = step['raw'].encode('utf-8')
        headers['Content-Type'] = 'application/json'
    connection = http.client.HTTPConnection('127.0.0.1', app.port, timeout=15)
    try:
        connection.request(step['method'], step['path'], body=data, headers=headers)
        response = connection.getresponse()
        payload = response.read()
        got = {key.lower(): value for key, value in response.getheaders()}
        kept = {key: got[key] for key in KEEP if key in got}
        if not payload:
            kept.pop('content-type', None)
        body = None
        if payload:
            try:
                body = json.loads(payload.decode('utf-8'))
            except ValueError:
                body = {'_raw': payload.decode('utf-8', 'replace')[:200]}
        return {'status': response.status, 'headers': kept, 'body': body}
    finally:
        connection.close()


def run(case, repo, assets):
    data_dir = tempfile.mkdtemp(prefix='kanban-data-')
    app = App(repo, data_dir)
    observed, tokens = [], {}
    problem = app.start()
    if problem:
        return {'startup': problem, 'steps': []}
    try:
        for step in case['steps']:
            if 'restart' in step:
                app.stop(step['restart'])
                problem = app.start()
                if problem:
                    observed.append({'restart_failed': problem})
                    break
                observed.append({'restart': 'ok'})
                continue
            if 'scan' in step:
                blob = b''
                for folder, _, names in os.walk(data_dir):
                    for name in names:
                        with open(os.path.join(folder, name), 'rb') as handle:
                            blob += handle.read()
                observed.append({'scan': {'found': [s for s in step['scan'] if s.encode() in blob]}})
                continue
            try:
                result = request(app, step, tokens)
            except Exception as error:  # noqa: BLE001 - recorded as an observation
                result = {'exception': type(error).__name__}
            body = result.get('body')
            if result.get('status') == 200 and isinstance(body, dict) and isinstance(body.get('token'), str):
                if step.get('save'):
                    tokens[step['save']] = body['token']
                if re.fullmatch(r'[0-9a-f]{32}', body['token']):
                    body['token'] = '<token>'
            observed.append(result)
    finally:
        app.stop('kill')
    return {'startup': None, 'steps': observed}
