"""Dev copy of the "Orbit Admin" dashboard (standard library only).

    python site/server.py --port 8002 [--config site/config.json]

Log in at /login. The hidden evaluation runs other variants of this app (other users, sizes, delays, limits,
class names, DOM nesting). The task statement lists what stays stable.
"""
import argparse
import html
import json
import random
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

DEFAULTS = {
    'seed': 1, 'nonce': 'dev-nonce', 'api_prefix': 'api', 'delay_ms': [20, 150], 'as_of': '2026-03-01', 'tz_offset_min': 120,
    'users': [], 'per_page': 10, 'log_page': 8, 'session_requests': 0, 'rate_limit': {'max': 0, 'window': 1.0, 'retry_after': 1},
    'users_creds': [{'username': 'auditor', 'password': 'audit-pass'}], 'classes': {}, 'wrap': 0, 'state_keys': {},
}
CLASS_NAMES = ['page', 'nav', 'table', 'row', 'cell', 'btn', 'combo', 'list', 'opt', 'tab', 'panel', 'toast', 'field', 'error']
ROLES = ['admin', 'editor', 'viewer', 'billing', 'support']
STATUSES = ['active', 'suspended', 'invited']


class Store:
    def __init__(self, config):
        self.cfg = {**DEFAULTS, **config}
        self.rng = random.Random(self.cfg['seed'])
        self.lock = threading.RLock()
        self.users = {u['id']: u for u in self.cfg['users']}
        self.sessions, self.tokens = {}, {}
        self.hits = {}
        self.blocked_until = {}

    def delay(self):
        lo, hi = self.cfg['delay_ms']
        with self.lock:
            value = self.rng.uniform(lo, hi)
        time.sleep(value / 1000)

    def query_users(self, q):
        items = list(self.cfg['users'])
        role, status, text = q.get('role'), q.get('status'), (q.get('q') or '').strip().lower()
        if role:
            items = [u for u in items if u['role'] == role]
        if status:
            items = [u for u in items if u['status'] == status]
        if text:
            items = [u for u in items if text in u['name'].lower() or text in u['email'].lower() or text in u['username'].lower()]
        key = {'name': lambda u: (u['name'].casefold(), u['id']), 'email': lambda u: (u['email'], u['id']), 'role': lambda u: (u['role'], u['id']),
               'status': lambda u: (u['status'], u['id']), 'last_login': lambda u: (u['last_login'] or '', u['id'])}[q.get('sort', 'name')]
        items.sort(key=key, reverse=q.get('dir') == 'desc')
        per = self.cfg['per_page']
        pages = max(1, -(-len(items) // per))
        page = min(max(1, int(q.get('page') or 1)), pages)
        return {'rows': [self.row(u) for u in items[(page - 1) * per:page * per]], 'page': page, 'pages': pages, 'total': len(items)}

    def row(self, u):
        return {k: u[k] for k in ('id', 'name', 'username', 'email', 'role', 'status', 'last_login')}


CSS = """
body{font-family:system-ui,sans-serif;margin:0;background:#f4f5f7;color:#222}
.{page}{max-width:1000px;margin:20px auto;background:#fff;padding:20px;border:1px solid #ddd}
.{nav}{display:flex;gap:16px;margin-bottom:12px}.{table}{border-collapse:collapse;width:100%}.{table} td,.{table} th{border-bottom:1px solid #eee;padding:6px;text-align:left}
.{btn}{padding:6px 12px;margin:2px;cursor:pointer}.{combo}{position:relative;display:inline-block;margin-right:12px}
.{list}{position:absolute;z-index:5;background:#fff;border:1px solid #888;margin:0;padding:0;list-style:none;min-width:160px}
.{opt}{padding:6px 10px;cursor:pointer}.{opt}:hover{background:#eef}.{tab}{padding:8px 14px;border:1px solid #ccc;background:#eee;cursor:pointer}
.{tab}[aria-selected=true]{background:#fff;font-weight:600}.{panel}{border:1px solid #ccc;padding:12px;min-height:80px}
.{toast}{position:fixed;right:16px;bottom:16px;background:#fff3cd;border:1px solid #cc9a06;padding:10px 14px;z-index:20}
.{field}{display:block;margin:8px 0}.{error}{color:#b00020}[aria-busy=true]{opacity:.55}
"""

SHELL = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Orbit Admin</title><style>__CSS__</style></head><body>__OPEN__
<div class="__page__"><nav class="__nav__" aria-label="Main"><a href="/">Dashboard</a><a href="/users">Users</a></nav><div id="app"></div></div>__CLOSE__
<div id="toast-root"></div><script>window.APP = __APP__;</script><script>__JS__</script></body></html>"""

LOGIN = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Sign in</title><style>__CSS__</style></head><body>__OPEN__
<div class="__page__"><h1>Orbit Admin</h1><h2>Sign in</h2>__NOTICE__<form method="post" action="/login">
<input type="hidden" name="csrf_token" value="__TOKEN__"><input type="hidden" name="next" value="__NEXT__">
<label class="__field__">Username <input name="username" type="text" autocomplete="username"></label>
<label class="__field__">Password <input name="password" type="password" autocomplete="current-password"></label>
<button class="__btn__" type="submit">Sign in</button></form></div>__CLOSE__</body></html>"""

JS = r"""
(function(){
const A = window.APP, C = A.classes, SK = A.state_keys, root = document.getElementById('app'), FRAME = window.top !== window;
function h(tag, attrs, ...kids){
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})){ if (k === 'class') n.className = v; else if (k.startsWith('on')) n[k] = v; else if (v === true) n.setAttribute(k, ''); else if (v !== false && v != null) n.setAttribute(k, v); }
  kids.flat().forEach(c => n.append(c)); return n;
}
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
async function api(path){
  for (;;){
    const resp = await fetch('/' + A.prefix + path, {headers: {'X-Nonce': A.nonce}});
    if (resp.status === 401){ top.location.href = '/login?expired=1&next=' + encodeURIComponent(top.location.pathname + top.location.search); throw new Error('expired'); }
    if (resp.status === 429){
      const secs = parseInt(resp.headers.get('Retry-After') || '1', 10);
      await new Promise((resolve) => {
        const doc = document, host = doc.getElementById('toast-root'); host.innerHTML = '';
        const t = h('div', {class: C.toast, role: 'status', 'data-testid': 'rate-limit-toast', 'data-retry-after': String(secs)}, 'Too many requests. Please retry in ' + secs + ' s. ');
        const b = h('button', {type: 'button', class: C.btn}, 'Retry'); b.onclick = () => { host.innerHTML = ''; resolve(); }; t.append(b); host.append(t);
      });
      continue;
    }
    return resp.json();
  }
}
function when(iso){ if (!iso) return 'Never'; const d = new Date(Date.parse(iso) + A.tz_offset_min * 60000); return d.toISOString().slice(0, 16).replace('T', ' ') + ' (UTC' + (A.tz_offset_min >= 0 ? '+' : '-') + String(Math.floor(Math.abs(A.tz_offset_min) / 60)).padStart(2, '0') + ':' + String(Math.abs(A.tz_offset_min) % 60).padStart(2, '0') + ')'; }
function timeEl(iso, testid){ return iso ? h('time', {datetime: iso, 'data-testid': testid}, when(iso)) : h('span', {'data-testid': testid}, 'Never'); }
function combo(label, items, value, onpick, state){
  const open = state.open === label;
  const cur = items.find(i => i.value === value);
  const btn = h('button', {type: 'button', role: 'combobox', class: C.btn, 'aria-label': label, 'aria-haspopup': 'listbox', 'aria-expanded': open ? 'true' : 'false'}, cur ? cur.text : items[0].text);
  btn.onclick = () => { state.open = open ? null : label; state.render(); };
  const box = h('div', {class: C.combo}, label + ' ', btn);
  if (open){
    const ul = h('ul', {role: 'listbox', 'aria-label': label, class: C.list});
    items.forEach(i => { const li = h('li', {role: 'option', class: C.opt, 'aria-selected': i.value === value ? 'true' : 'false', tabindex: '-1'}, i.text); li.onclick = () => { state.open = null; onpick(i.value); }; ul.append(li); });
    box.append(ul);
  }
  return box;
}
// ---------------- pages
function dashboard(){
  const when_ = h('span', {'data-testid': 'as-of-date', 'aria-busy': 'true'}, '…'), total = h('span', {'data-testid': 'stat-users'}, '…');
  root.append(h('h1', {}, 'Dashboard'), h('p', {}, 'Data as of ', when_), h('p', {}, 'Total users: ', total));
  api('/summary').then(d => { when_.textContent = d.as_of; when_.removeAttribute('aria-busy'); total.textContent = String(d.total_users); });
}
function usersPage(){
  const q = new URLSearchParams(location.search);
  const S = {role: q.get(SK.role) || '', status: q.get(SK.status) || '', q: q.get(SK.q) || '', sort: q.get(SK.sort) || 'name', dir: q.get(SK.dir) || 'asc', page: parseInt(q.get(SK.page) || '1', 10), open: null, data: null, busy: true};
  let gen = 0, timer = null;
  const roles = [{value: '', text: 'Any role'}].concat(A.roles.map(r => ({value: r, text: r[0].toUpperCase() + r.slice(1)})));
  const statuses = [{value: '', text: 'Any status'}].concat(A.statuses.map(r => ({value: r, text: r[0].toUpperCase() + r.slice(1)})));
  async function load(){
    const my = ++gen; S.busy = true; draw();
    const p = new URLSearchParams({role: S.role, status: S.status, q: S.q, sort: S.sort, dir: S.dir, page: S.page});
    const keep = new URLSearchParams(); keep.set(SK.role, S.role); keep.set(SK.status, S.status); keep.set(SK.q, S.q); keep.set(SK.sort, S.sort); keep.set(SK.dir, S.dir); keep.set(SK.page, S.page);
    history.replaceState({}, '', '/users?' + keep);
    const d = await api('/users?' + p); if (my !== gen) return; S.data = d; S.page = d.page; S.busy = false; draw();
  }
  function setf(k, v){ S[k] = v; S.page = 1; load(); }
  function th(label, key){ const th = h('th', {scope: 'col', 'aria-sort': S.sort === key ? (S.dir === 'asc' ? 'ascending' : 'descending') : 'none'});
    th.append(h('button', {type: 'button', class: C.btn, onclick: () => { if (S.sort === key) S.dir = S.dir === 'asc' ? 'desc' : 'asc'; else { S.sort = key; S.dir = 'asc'; } S.page = 1; load(); }}, 'Sort by ' + label)); return th; }
  function draw(){
    const hadFocus = document.activeElement && document.activeElement.getAttribute && document.activeElement.getAttribute('aria-label') === 'Search users';
    root.innerHTML = '';
    const search = h('input', {type: 'search', role: 'searchbox', 'aria-label': 'Search users', value: S.q}); 
    search.oninput = () => { clearTimeout(timer); timer = setTimeout(() => setf('q', search.value), 350); };
    const cs = {get open(){ return S.open; }, set open(v){ S.open = v; }, render: draw};
    const controls = h('div', {}, h('label', {}, 'Search ', search), combo('Role', roles, S.role, v => setf('role', v), cs), combo('Status', statuses, S.status, v => setf('status', v), cs));
    const table = h('table', {class: C.table, 'aria-label': 'Users', 'aria-busy': S.busy ? 'true' : null});
    table.append(h('thead', {}, h('tr', {}, th('Name', 'name'), h('th', {}, 'Username'), th('Email', 'email'), th('Role', 'role'), th('Status', 'status'), th('Last login', 'last_login'))));
    const body = h('tbody', {});
    (S.data ? S.data.rows : []).forEach(u => body.append(h('tr', {class: C.row, 'data-testid': 'user-row', 'data-user-id': u.id},
      h('td', {class: C.cell}, h('a', {href: '/users/' + u.id, 'data-testid': 'user-link'}, u.name)), h('td', {class: C.cell, 'data-testid': 'cell-username'}, u.username),
      h('td', {class: C.cell, 'data-testid': 'cell-email'}, u.email), h('td', {class: C.cell, 'data-testid': 'cell-role'}, u.role), h('td', {class: C.cell, 'data-testid': 'cell-status'}, u.status),
      h('td', {class: C.cell}, timeEl(u.last_login, 'cell-last-login')))));
    table.append(body);
    const d = S.data;
    const info = h('span', {'data-testid': 'page-info', role: 'status'}, d ? 'Page ' + d.page + ' of ' + d.pages : '');
    const count = h('span', {'data-testid': 'result-count'}, d ? d.total + ' users' : '');
    const pager = h('div', {}, h('button', {type: 'button', class: C.btn, disabled: !d || S.busy || d.page <= 1, onclick: () => { S.page--; load(); }}, 'Previous page'), info, ' ',
      h('button', {type: 'button', class: C.btn, disabled: !d || S.busy || d.page >= d.pages, onclick: () => { S.page++; load(); }}, 'Next page'), ' ', count);
    root.append(h('h1', {}, 'Users'), controls, table, pager);
    if (hadFocus){ search.focus(); search.setSelectionRange(search.value.length, search.value.length); }
  }
  document.addEventListener('click', (e) => { if (S.open && !e.target.closest('[role=combobox],[role=listbox]')) { S.open = null; draw(); } });
  load();
}
function detailPage(){
  const id = location.pathname.split('/')[2];
  const S = {tab: 'Profile', cache: {}};
  const TABS = ['Profile', 'Security', 'API keys', 'Activity'];
  const panel = h('div', {role: 'tabpanel', class: C.panel, 'aria-busy': 'true', 'data-testid': 'tab-panel'});
  const tablist = h('div', {role: 'tablist', 'aria-label': 'User sections'});
  const title = h('h1', {'data-testid': 'user-name'}, '…');
  root.append(title, tablist, panel);
  function tabs(){ tablist.innerHTML = ''; TABS.forEach(t => { const b = h('button', {type: 'button', role: 'tab', class: C.tab, 'aria-selected': S.tab === t ? 'true' : 'false'}, t); b.onclick = () => show(t); tablist.append(b); }); }
  async function show(t){
    S.tab = t; tabs(); panel.setAttribute('aria-busy', 'true'); panel.innerHTML = 'Loading…'; const my = t;
    let content;
    if (t === 'Profile'){ const d = await api('/users/' + id); title.textContent = d.name; content = h('dl', {'data-testid': 'profile'},
      ...[['Username', 'profile-username', d.username], ['Email', 'profile-email', d.email], ['Role', 'profile-role', d.role], ['Status', 'profile-status', d.status]].flatMap(([k, tid, v]) => [h('dt', {}, k), h('dd', {'data-testid': tid}, v)]),
      h('dt', {}, 'Last login'), h('dd', {}, timeEl(d.last_login, 'profile-last-login')), h('dt', {}, 'Created'), h('dd', {}, timeEl(d.created_at, 'profile-created'))); }
    else if (t === 'Security'){ const d = await api('/users/' + id + '/security'); content = h('div', {}, h('p', {}, 'Two-factor authentication: ', h('strong', {'data-testid': 'mfa-status'}, d.mfa ? 'Enabled' : 'Disabled')), h('p', {}, 'Password changed: ', timeEl(d.password_changed, 'password-changed'))); }
    else if (t === 'API keys'){ const d = await api('/users/' + id + '/keys'); const tb = h('tbody', {});
      d.keys.forEach(k => tb.append(h('tr', {'data-testid': 'key-row'}, h('td', {'data-testid': 'key-id'}, k.id), h('td', {'data-testid': 'key-name'}, k.name), h('td', {'data-testid': 'key-status'}, k.status), h('td', {}, timeEl(k.created_at, 'key-created')))));
      content = h('div', {}, h('table', {class: C.table, 'aria-label': 'API keys'}, h('thead', {}, h('tr', {}, h('th', {}, 'Key'), h('th', {}, 'Name'), h('th', {}, 'Status'), h('th', {}, 'Created'))), tb), d.keys.length ? '' : h('p', {'data-testid': 'no-keys'}, 'No API keys')); }
    else { content = h('iframe', {src: '/users/' + id + '/activity', title: 'Activity log', width: '900', height: '420'}); }
    if (S.tab !== my) return; panel.innerHTML = ''; panel.append(content); panel.removeAttribute('aria-busy');
  }
  tabs(); show('Profile');
}
function activityPage(){
  const id = location.pathname.split('/')[2];
  const body = h('tbody', {}), end = h('p', {'data-testid': 'log-end', hidden: true}, 'End of log'), more = h('div', {});
  const wrap = h('div', {'data-testid': 'activity-log', 'aria-busy': 'true'}, h('table', {class: C.table, 'aria-label': 'Activity'}, h('tbody', {})));
  let cursor = null;
  root.append(h('h2', {}, 'Activity'), h('table', {class: C.table, 'aria-label': 'Activity log', 'data-testid': 'log-table'}, body), more, end);
  async function load(){
    more.innerHTML = ''; const d = await api('/users/' + id + '/log' + (cursor ? '?before=' + cursor : ''));
    d.events.forEach(e => body.append(h('tr', {'data-testid': 'log-entry'}, h('td', {}, timeEl(e.ts, 'log-time')), h('td', {'data-testid': 'log-actor'}, e.actor), h('td', {'data-testid': 'log-action'}, e.action), h('td', {'data-testid': 'log-detail'}, e.detail))));
    cursor = d.next;
    if (d.next){ const b = h('button', {type: 'button', class: C.btn}, 'Load older events'); b.onclick = load; more.append(b); } else end.hidden = false;
  }
  load();
}
const path = location.pathname;
if (path === '/') dashboard(); else if (path === '/users') usersPage(); else if (/^\/users\/[^/]+\/activity$/.test(path)) activityPage(); else if (/^\/users\/[^/]+$/.test(path)) detailPage();
})();
"""


def make_handler(st):
    cfg = st.cfg
    prefix = '/' + cfg['api_prefix']
    classes = {n: cfg['classes'].get(n, 'o-' + n) for n in CLASS_NAMES}
    css = CSS.replace('{', '{{').replace('}', '}}')
    for n in CLASS_NAMES:
        css = css.replace('{{' + n + '}}', classes[n])
    css = css.replace('{{', '{').replace('}}', '}')

    def skin(page):
        page = page.replace('__CSS__', css).replace('__OPEN__', '<div>' * cfg['wrap']).replace('__CLOSE__', '</div>' * cfg['wrap'])
        for n in CLASS_NAMES:
            page = page.replace(f'__{n}__', classes[n])
        return page

    app = {'classes': classes, 'prefix': cfg['api_prefix'], 'nonce': cfg['nonce'], 'tz_offset_min': cfg['tz_offset_min'], 'roles': ROLES,
           'statuses': STATUSES, 'state_keys': cfg['state_keys'] or {k: k for k in ('role', 'status', 'q', 'sort', 'dir', 'page')}}
    shell = skin(SHELL).replace('__APP__', json.dumps(app)).replace('__JS__', JS)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *a):
            pass

        def cookies(self):
            out = {}
            for part in (self.headers.get('Cookie') or '').split(';'):
                if '=' in part:
                    k, v = part.strip().split('=', 1)
                    out[k] = v
            return out

        def send(self, code, body, ctype='application/json', headers=()):
            data = body if isinstance(body, bytes) else (body.encode() if isinstance(body, str) else json.dumps(body).encode())
            self.send_response(code)
            self.send_header('Content-Type', ctype + '; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def redirect(self, location, headers=()):
            self.send(302, b'', 'text/plain', [('Location', location), *headers])

        def login_page(self, query, error=''):
            pre = self.cookies().get('pre') or secrets.token_hex(8)
            token = secrets.token_hex(12)
            with st.lock:
                st.tokens[token] = pre
            notice = ''
            if error:
                notice = f'<div class="{classes["error"]}" role="alert" data-testid="login-error">{html.escape(error)}</div>'
            elif query.get('expired'):
                notice = '<p role="status" data-testid="login-notice">Your session has timed out. Please sign in again.</p>'
            nxt = query.get('next', ['/users'])[0] if isinstance(query.get('next'), list) else '/users'
            if not nxt.startswith('/'):
                nxt = '/users'
            page = skin(LOGIN).replace('__TOKEN__', token).replace('__NOTICE__', notice).replace('__NEXT__', html.escape(nxt))
            self.send(200, page, 'text/html', [('Set-Cookie', f'pre={pre}; Path=/; HttpOnly')])

        def authenticate(self):
            """Return the session or None; counts the request and applies the session timeout."""
            sid = self.cookies().get('sid')
            with st.lock:
                sess = st.sessions.get(sid)
                if not sess:
                    return None
                sess['count'] += 1
                if cfg['session_requests'] and sess['count'] > cfg['session_requests']:
                    st.sessions.pop(sid, None)
                    return None
                return sess

        def do_GET(self):
            url = urlparse(self.path)
            query = parse_qs(url.query)
            path = url.path
            if path == '/login':
                return self.login_page(query)
            is_api = path.startswith(prefix + '/')
            is_page = path in ('/', '/users') or path.startswith('/users/')
            if not (is_api or is_page):
                return self.send(404, {'error': 'not found'})
            sess = self.authenticate()
            if not sess:
                if is_api:
                    return self.send(401, {'error': 'unauthorized'})
                return self.redirect('/login?expired=1&next=' + (path + ('?' + url.query if url.query else '')))
            if is_page:
                return self.send(200, shell, 'text/html')
            if self.headers.get('X-Nonce') != cfg['nonce']:
                return self.send(403, {'error': 'forbidden'})
            rl = cfg['rate_limit']
            if rl['max']:
                now = time.time()
                with st.lock:
                    if now < sess.get('blocked', 0):
                        return self.send(429, {'error': 'rate limited'}, headers=[('Retry-After', str(rl['retry_after']))])
                    sess['hits'] = [t for t in sess.get('hits', []) if now - t < rl['window']] + [now]
                    if len(sess['hits']) > rl['max']:
                        sess['blocked'] = now + rl['retry_after']
                        sess['hits'] = []
                        return self.send(429, {'error': 'rate limited'}, headers=[('Retry-After', str(rl['retry_after']))])
            st.delay()
            parts = path[len(prefix):].strip('/').split('/')
            if parts == ['summary']:
                return self.send(200, {'as_of': cfg['as_of'], 'total_users': len(cfg['users'])})
            if parts == ['users']:
                return self.send(200, st.query_users({k: v[0] for k, v in query.items()}))
            user = st.users.get(parts[1]) if len(parts) >= 2 and parts[0] == 'users' else None
            if user is None:
                return self.send(404, {'error': 'unknown user'})
            if len(parts) == 2:
                return self.send(200, {k: user[k] for k in ('id', 'name', 'username', 'email', 'role', 'status', 'last_login', 'created_at')})
            if parts[2] == 'security':
                return self.send(200, {'mfa': user['mfa'], 'password_changed': user['password_changed']})
            if parts[2] == 'keys':
                return self.send(200, {'keys': user['keys']})
            if parts[2] == 'log':
                events = sorted(user['log'], key=lambda e: (e['ts'], e['detail']), reverse=True)
                start = int(query.get('before', ['0'])[0])
                page = events[start:start + cfg['log_page']]
                nxt = start + cfg['log_page'] if start + cfg['log_page'] < len(events) else None
                return self.send(200, {'events': page, 'next': nxt})
            self.send(404, {'error': 'not found'})

        def do_POST(self):
            url = urlparse(self.path)
            body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
            if url.path != '/login':
                return self.send(404, {'error': 'not found'})
            form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            pre = self.cookies().get('pre')
            with st.lock:
                valid = pre is not None and st.tokens.pop(form.get('csrf_token'), None) == pre
            if not valid:
                return self.login_page({}, 'Invalid or expired form token. Please try again.')
            if not any(u['username'] == form.get('username') and u['password'] == form.get('password') for u in cfg['users_creds']):
                return self.login_page({}, 'Invalid username or password.')
            sid = secrets.token_hex(16)
            with st.lock:
                st.sessions[sid] = {'count': 0}
            nxt = form.get('next') or '/users'
            self.redirect(nxt if nxt.startswith('/') else '/users', [('Set-Cookie', f'sid={sid}; Path=/; HttpOnly')])

    return Handler


def main(config):
    st = Store(config)
    server = ThreadingHTTPServer(('127.0.0.1', int(config.get('port', 8002))), make_handler(st))
    server.daemon_threads = True
    print('READY', server.server_address[1], flush=True)
    server.serve_forever()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8002)
    parser.add_argument('--config', default=None)
    args = parser.parse_args()
    cfg = json.load(open(args.config or __file__.rsplit('/', 1)[0] + '/config.json'))
    cfg['port'] = args.port
    main(cfg)
