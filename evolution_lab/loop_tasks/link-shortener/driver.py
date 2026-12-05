"""Runs one scenario against the candidate shortener and returns what it observed."""
import concurrent.futures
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

KEEP = ('location', 'www-authenticate', 'allow', 'content-type', 'cache-control', 'retry-after', 'x-ratelimit-limit',
        'x-ratelimit-remaining', 'x-ratelimit-reset', 'content-disposition')
GEN = re.compile(r'GEN_([A-Za-z0-9]+)_')
ALPHABET = set('23456789abcdefghjkmnpqrstuvwxyz')
RESERVED = {'api', 'admin', 'static', 'health', 'login', 'links', 'robots', 'favicon'}

SNAPSHOT = r'''
() => {
  const visible = (el) => !!el && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
  const text = (el) => (el ? el.textContent.trim() : null);
  const error = document.querySelector('[data-testid=admin-error]');
  const total = document.querySelector('[data-testid=total]');
  const rows = [...document.querySelectorAll('[data-testid=link-row]')].map((tr) => {
    const cells = [...tr.children];
    return cells.slice(0, 5).map((c) => c.textContent).concat([[...tr.querySelectorAll('button')].map((b) => b.textContent.trim())]);
  });
  const sort = {};
  document.querySelectorAll('[role=columnheader], th').forEach((th) => {
    const button = th.querySelector('button');
    if (button) sort[button.textContent.trim()] = th.getAttribute('aria-sort');
  });
  const table = document.querySelector('table');
  return {error: visible(error) ? text(error) : null, total: visible(total) ? text(total) : null,
          table: visible(table), sort: visible(table) ? sort : null, rows: visible(table) ? rows : []};
}
'''


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class App:
    def __init__(self, repo, data_dir, config):
        self.repo, self.data_dir, self.config, self.process, self.port = repo, data_dir, config, None, None

    def start(self):
        self.port = free_port()
        env = dict(os.environ, TZ=self.config['tz'])
        self.process = subprocess.Popen(
            [sys.executable, '-m', 'shortener', '--port', str(self.port), '--data-dir', self.data_dir,
             '--admin-token', self.config['admin_token'], '--rate-limit', str(self.config['limit']),
             '--rate-window', str(self.config['window'])],
            cwd=self.repo, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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


class Runner:
    def __init__(self, app, config):
        self.app, self.config, self.codes, self.seen = app, config, {}, set()
        self.playwright = self.browser = self.context = self.page = None
        self.inflight, self.last_event, self.dialogs = 0, 0.0, []

    # ----------------------------------------------------------------- http
    def substitute(self, text):
        return GEN.sub(lambda m: self.codes.get(m.group(1), 'missing-code'), text)

    def wire(self, step):
        headers = {'X-Test-Now': step['now'], 'Host': self.config['host']}
        headers.update(step.get('headers', {}))
        data = None
        if 'json' in step:
            data = json.dumps(step['json']).encode()
            headers['Content-Type'] = 'application/json'
        elif 'raw' in step:
            data = step['raw'].encode('utf-8')
            headers['Content-Type'] = 'application/json'
        return headers, data

    def request(self, method, path, headers, data):
        connection = http.client.HTTPConnection('127.0.0.1', self.app.port, timeout=15)
        try:
            connection.request(method, self.substitute(path), body=data, headers=headers)
            response = connection.getresponse()
            payload = response.read()
            got = {key.lower(): value for key, value in response.getheaders()}
            kept = {key: got[key] for key in KEEP if key in got}
            kind = got.get('content-type', '')
            if not payload:
                body = None
                kept.pop('content-type', None) if response.status in (204, 301, 302) else None
            elif kind.startswith('application/json'):
                try:
                    body = json.loads(payload.decode('utf-8'))
                except ValueError:
                    body = {'_unparsable': payload.decode('utf-8', 'replace')[:100]}
            elif kind.startswith('text/csv'):
                body = payload.decode('utf-8', 'replace')
            else:
                body = '<static>'
            return {'status': response.status, 'headers': kept, 'body': body}
        finally:
            connection.close()

    def normalize(self, result, save):
        text = json.dumps(result)
        for name, code in self.codes.items():
            text = text.replace(code, 'GEN_%s_' % name)
        return json.loads(text)

    def http_step(self, step):
        headers, data = self.wire(step)
        result = self.request(step['method'], step['path'], headers, data)
        save = step.get('save')
        if save:
            body = result.get('body')
            ok = False
            if result['status'] == 201 and isinstance(body, dict) and isinstance(body.get('code'), str):
                code = body['code']
                ok = (len(code) == 7 and set(code) <= ALPHABET and code not in RESERVED and code.lower() not in self.seen)
                self.seen.add(code.lower())
                self.codes[save] = code
            result = self.normalize(result, save)
            if result['status'] == 201:
                result['gen_ok'] = ok
            return result
        return self.normalize(result, None)

    def burst_step(self, step):
        headers = {'X-Test-Now': step['now'], 'Host': self.config['host']}
        if step['burst'] == 'clicks':
            jobs = [('GET', '/' + step['code'], headers, None)] * step['count']
        else:
            headers['Authorization'] = 'Bearer ' + step['token']
            headers['Content-Type'] = 'application/json'
            jobs = [('POST', '/api/links', headers, json.dumps(step['json']).encode())] * step['count']
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(step['count'], 16)) as pool:
            futures = [pool.submit(lambda j=j: self.request(*j)) for j in jobs]
            results = []
            for future in futures:
                try:
                    results.append(future.result())
                except Exception as error:  # noqa: BLE001
                    results.append({'status': type(error).__name__, 'body': None})
        summary = {}
        for result in results:
            summary[str(result['status'])] = summary.get(str(result['status']), 0) + 1
        if step['burst'] == 'codes':
            codes = [r['body'].get('code') for r in results if isinstance(r.get('body'), dict)]
            summary['unique'] = len({str(c).lower() for c in codes}) == len(codes)
            summary['format'] = all(isinstance(c, str) and len(c) == 7 and set(c) <= ALPHABET for c in codes)
        return {'burst': summary}

    # ----------------------------------------------------------------- browser
    def open_browser(self):
        from playwright.sync_api import sync_playwright
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch(headless=True)

    def new_page(self):
        if self.context is not None:
            self.context.close()
        self.context = self.browser.new_context()
        self.page = self.context.new_page()
        self.page.set_default_timeout(3000)
        self.inflight, self.last_event = 0, time.time()

        def started(_):
            self.inflight += 1
            self.last_event = time.time()

        def done(_):
            self.inflight -= 1
            self.last_event = time.time()
        self.page.on('request', started)
        self.page.on('requestfinished', done)
        self.page.on('requestfailed', done)
        self.page.on('dialog', self.on_dialog)

    def on_dialog(self, dialog):
        self.dialogs.append(dialog.message)
        (dialog.accept if self.accept else dialog.dismiss)()

    def settle(self):
        deadline = time.time() + 6
        self.page.wait_for_timeout(60)
        while time.time() < deadline:
            if self.inflight <= 0 and time.time() - self.last_event > 0.2:
                break
            self.page.wait_for_timeout(40)

    def ui_step(self, step):
        from playwright.sync_api import Error
        if self.browser is None:
            self.open_browser()
        action = step['ui']
        self.context and self.context.set_extra_http_headers({'X-Test-Now': step['now']})
        self.dialogs = []
        self.accept = step.get('accept', True)
        try:
            if action == 'open':
                self.new_page()
                self.context.set_extra_http_headers({'X-Test-Now': step['now']})
                self.page.goto('http://127.0.0.1:%d/admin' % self.app.port)
            elif action == 'reload':
                self.page.reload()
            elif action in ('load', 'enter'):
                box = self.page.get_by_label('Admin token', exact=True)
                box.fill(step['token'])
                if action == 'enter':
                    box.press('Enter')
                else:
                    self.page.get_by_role('button', name='Load', exact=True).click()
            elif action == 'sort':
                header = self.page.get_by_role('columnheader', name=step['column'], exact=True).get_by_role('button')
                if header.count() and header.first.is_visible():
                    header.first.click()
            else:
                row = self.page.locator('[data-testid=link-row][data-code="%s"]' % step['code'])
                label = 'Delete' if action == 'delete' else re.compile('^(Disable|Enable)$')
                row.get_by_role('button', name=label).click()
            self.settle()
            snapshot = self.page.evaluate(SNAPSHOT)
        except Error as error:
            return {'ui_error': type(error).__name__ + ': ' + str(error).splitlines()[0][:120]}
        snapshot['dialog'] = self.dialogs[0] if self.dialogs else None
        return {'ui': snapshot}

    def close(self):
        for thing in (self.context, self.browser):
            try:
                thing and thing.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            self.playwright and self.playwright.stop()
        except Exception:  # noqa: BLE001
            pass


def run(case, repo, assets):
    data_dir = tempfile.mkdtemp(prefix='shortener-data-')
    app = App(repo, data_dir, case['config'])
    problem = app.start()
    if problem:
        return {'startup': problem, 'steps': []}
    runner = Runner(app, case['config'])
    observed = []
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
            try:
                if 'ui' in step:
                    result = runner.ui_step(step)
                elif 'burst' in step:
                    result = runner.burst_step(step)
                else:
                    result = runner.http_step(step)
            except Exception as error:  # noqa: BLE001 - recorded as an observation
                result = {'exception': type(error).__name__}
            observed.append(result)
            if 'ui_error' in result:
                break  # the check reports the first difference only
    finally:
        runner.close()
        app.stop('kill')
    return {'startup': None, 'steps': observed}
