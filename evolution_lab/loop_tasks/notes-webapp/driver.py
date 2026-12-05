"""Runs one notes-webapp scenario (API steps or browser actions) against the candidate app."""
import datetime
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time

SNAPSHOT = r'''
() => {
  const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const canon = (node) => {
    if (node.nodeType === 3) return esc(node.data);
    if (node.nodeType !== 1) return '';
    const name = node.tagName.toLowerCase();
    const attrs = [...node.attributes].sort((a, b) => (a.name < b.name ? -1 : 1))
      .map((a) => ' ' + a.name + '="' + esc(a.value) + '"').join('');
    return '<' + name + attrs + '>' + [...node.childNodes].map(canon).join('') + '</' + name + '>';
  };
  const visible = (el) => !!el && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
  const all = (selector, root) => [...(root || document).querySelectorAll(selector)];
  const label = (text) => document.querySelector('[aria-label="' + text + '"]');
  const items = all('[data-testid=note-item]').map((li) => ({
    id: Number(li.getAttribute('data-note-id')),
    title: (li.querySelector('[data-testid=note-title]') || {}).textContent,
    tags: all('[data-testid=note-tag]', li).map((e) => e.textContent),
    pinned: li.getAttribute('data-pinned') === 'true',
    selected: li.getAttribute('aria-selected') === 'true',
    buttons: all('button', li).map((b) => b.textContent.trim()),
  }));
  const form = document.querySelector('[data-testid=editor]');
  let editor = null;
  if (form) {
    const preview = form.querySelector('[data-testid=preview]');
    const banner = form.querySelector('[data-testid=conflict-banner]');
    const error = form.querySelector('[data-testid=form-error]');
    const options = all('[data-testid=tag-suggestions] [role=option]', form);
    editor = {
      note_id: form.getAttribute('data-note-id') === '' ? null : Number(form.getAttribute('data-note-id')),
      version: form.getAttribute('data-version') === '' ? null : Number(form.getAttribute('data-version')),
      title: form.querySelector('[aria-label=Title]').value,
      body: form.querySelector('[aria-label=Body]').value,
      tags: form.querySelector('[aria-label=Tags]').value,
      preview: preview ? [...preview.childNodes].map(canon).join('') : null,
      banner: !!banner, banner_text: banner ? banner.querySelector('span').textContent : null,
      banner_buttons: banner ? all('button', banner).map((b) => b.textContent.trim()) : [],
      error: error ? error.textContent : null,
      suggestions: options.map((o) => o.textContent),
      active: options.findIndex((o) => o.getAttribute('aria-selected') === 'true'),
    };
  }
  const toast = document.querySelector('[data-testid=toast]');
  const focus = document.activeElement;
  return {
    items, editor,
    count: (document.querySelector('[data-testid=note-count]') || {}).textContent.trim(),
    empty: visible(document.querySelector('[data-testid=empty-state]')),
    toast: toast && visible(toast) ? { message: toast.querySelector('[data-testid=toast-message]').textContent,
                                       buttons: all('button', toast).map((b) => b.textContent.trim()),
                                       role: toast.getAttribute('role') } : null,
    search: label('Search notes').value,
    archived: [...document.querySelectorAll('input[type=checkbox]')].some((c) => c.checked),
    search_focused: focus === label('Search notes'),
  };
}
'''


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class App:
    def __init__(self, repo, data_dir):
        self.repo, self.data_dir, self.process, self.port = repo, data_dir, None, None

    def start(self, now):
        if self.port is None:
            self.port = free_port()  # restarts reuse the port so that open browser tabs keep working
        self.process = subprocess.Popen(
            [sys.executable, '-m', 'notes', '--port', str(self.port), '--data-dir', self.data_dir, '--now', now],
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

    def request(self, method, path, json_body=None, raw=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=15)
        data, headers = None, {}
        if json_body is not None:
            data, headers = json.dumps(json_body).encode(), {'Content-Type': 'application/json'}
        elif raw is not None:
            data, headers = raw.encode('utf-8'), {'Content-Type': 'application/json'}
        try:
            connection.request(method, path, body=data, headers=headers)
            response = connection.getresponse()
            payload = response.read()
            kept = {k.lower(): v for k, v in response.getheaders() if k.lower() in ('allow', 'content-type')}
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


def run_api(case, app, state):
    observed = []
    for step in case['steps']:
        if 'restart' in step:
            app.stop(step['restart'])
            problem = app.start(state['now'])
            if problem:
                observed.append({'restart_failed': problem})
                break
            observed.append({'restart': 'ok'})
            continue
        try:
            result = app.request(step['method'], step['path'], step.get('json'), step.get('raw'))
        except Exception as error:  # noqa: BLE001
            result = {'exception': type(error).__name__}
        if step['path'] == '/api/test/clock' and result.get('status') == 200:
            state['now'] = step['json']['now']
        observed.append(result)
    return observed


class Tabs:
    def __init__(self, context, app):
        self.context, self.app, self.pages, self.inflight = context, app, [], {}

    def open(self):
        page = self.context.new_page()
        self.inflight[id(page)] = 0

        def started(request):
            self.inflight[id(page)] += 1

        def finished(request):
            self.inflight[id(page)] -= 1
        page.on('request', started)
        page.on('requestfinished', finished)
        page.on('requestfailed', finished)
        page.goto('http://127.0.0.1:%d/' % self.app.port)
        self.pages.append(page)
        return page

    def settle(self, page):
        calm, deadline = 0, time.time() + 10
        while calm < 3 and time.time() < deadline:
            page.wait_for_timeout(25)  # also lets Playwright deliver the request events
            calm = calm + 1 if self.inflight[id(page)] <= 0 else 0


def scope(page, step):
    if 'item' in step:
        return page.locator('[data-testid=note-item][data-note-id="%d"]' % step['item'])
    return {'editor': page.locator('[data-testid=editor]'), 'toast': page.locator('[data-testid=toast]'),
            'banner': page.locator('[data-testid=conflict-banner]')}.get(step.get('within'), page)


def act(page, tabs, step, state):
    do = step['do']
    if do == 'new_button':
        page.get_by_role('button', name='New note', exact=True).click()
    elif do == 'button':
        scope(page, step).get_by_role('button', name=step['name'], exact=True).click()
    elif do == 'fill':
        page.get_by_label(step['label'], exact=True).fill(step['text'])
    elif do == 'press':
        page.keyboard.press(step['key'])
    elif do == 'blur':
        page.evaluate('document.activeElement && document.activeElement.blur()')
    elif do == 'option':
        page.get_by_role('option', name=step['name'], exact=True).click()
    elif do == 'archived':
        page.get_by_label('Show archived', exact=True).set_checked(step['value'])
    elif do == 'select':
        page.locator('[data-testid=note-item][data-note-id="%d"] [data-testid=note-title]' % step['item']).click()
    elif do == 'reload':
        page.reload()
    elif do == 'advance':
        tabs.context.clock.run_for(step['ms'])
        state['now'] = step['server_now']
        tabs.app.request('POST', '/api/test/clock', {'now': step['server_now']})
    else:
        raise ValueError('unknown action ' + do)


def run_ui(case, app, state):
    from playwright.sync_api import sync_playwright
    observed = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            context = browser.new_context(viewport={'width': 1000, 'height': 900})
            context.clock.install(time=case['browser_time'])
            context.set_default_timeout(5000)
            started = datetime.datetime.fromisoformat(case['browser_time'].replace('Z', '+00:00'))
            context.clock.pause_at(started + datetime.timedelta(seconds=1))  # frozen: only advance steps move time
            tabs = Tabs(context, app)
            for step in case['steps']:
                try:
                    if step['do'] == 'open':
                        page = tabs.open()
                    elif step['do'] == 'restart':
                        app.stop(step['mode'])
                        problem = app.start(state['now'])
                        if problem:
                            observed.append({'restart_failed': problem})
                            break
                        observed.append({'restart': 'ok'})
                        continue
                    elif step['do'] == 'api':  # direct API call (to change data behind the browser's back)
                        result = app.request(step['method'], step['path'], step.get('json'))
                        if step['path'] == '/api/test/clock' and result['status'] == 200:
                            state['now'] = step['json']['now']
                        observed.append(result)
                        continue
                    else:
                        page = tabs.pages[step['tab']]
                        if step['do'] != 'observe':
                            act(page, tabs, step, state)
                    tabs.settle(page)
                    if step['do'] in ('open', 'observe') or step.get('observe'):
                        observed.append(page.evaluate(SNAPSHOT))
                    else:
                        observed.append({'done': step['do']})
                except Exception as error:  # noqa: BLE001
                    observed.append({'exception': type(error).__name__ + ': ' + str(error).split('\n')[0][:160]})
                    break  # the check reports the first difference only
        finally:
            browser.close()
    return observed


def run(case, repo, assets):
    data_dir = tempfile.mkdtemp(prefix='notes-data-')
    app = App(repo, data_dir)
    problem = app.start(case['start'])
    if problem:
        return {'startup': problem, 'steps': []}
    state = {'now': case['start']}
    try:
        steps = run_ui(case, app, state) if case['kind'] == 'ui' else run_api(case, app, state)
    finally:
        app.stop('kill')
    return {'startup': None, 'steps': steps}
