"""Dev copy of the "Lakeside Studio" booking web app (standard library only).

    python site/server.py --port 8001 [--config site/config.json]

Login at /login, wizard at /book. The hidden evaluation runs other variants of this app (other services,
availability, delays, widgets, class names, DOM nesting). The task statement lists what stays stable.
"""
import argparse
import calendar
import datetime
import hashlib
import html
import json
import random
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

DEFAULTS = {
    'seed': 1, 'secret': 'dev-secret', 'nonce': 'dev-nonce', 'api_prefix': 'api', 'delay_ms': [30, 300], 'today': '2026-03-02',
    'horizon_days': 75, 'week_start': 'mon', 'time_format': '24h', 'country_code': '+49', 'session_requests': 0,
    'users': [{'username': 'demo', 'password': 'demo-pass'}], 'closed_weekdays': [5, 6], 'holidays': [],
    'catalog': [], 'booked': [], 'steal': [], 'existing': [],
    'ui': {'category': 'native', 'service': 'native', 'option': 'native'}, 'field_order': ['name', 'email', 'phone', 'notes', 'attachment'],
    'classes': {}, 'wrap': 0,
}
CLASS_NAMES = ['page', 'step', 'panel', 'field', 'input', 'btn', 'cell', 'slot', 'error', 'combo', 'list', 'opt', 'nav']
MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']
DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
STEPS = ['Service', 'Date', 'Time', 'Details', 'Review']
EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]{2,}$')
PHONE = re.compile(r'^\+\d{7,15}$')


class Store:
    def __init__(self, config):
        self.cfg = {**DEFAULTS, **config}
        self.rng = random.Random(self.cfg['seed'])
        self.lock = threading.RLock()
        self.today = datetime.date.fromisoformat(self.cfg['today'])
        self.services = {}
        self.service_category = {}
        for cat in self.cfg['catalog']:
            for svc in cat['services']:
                self.services[svc['id']] = svc
                self.service_category[svc['id']] = cat
        self.taken = {(b['service'], b['date'], b['time']) for b in self.cfg['booked']}
        self.stolen = set()
        self.steal = {(s['service'], s['date'], s['time']) for s in self.cfg['steal']}
        self.bookings = []
        for e in self.cfg['existing']:
            self.bookings.append({'id': 'seed%d' % len(self.bookings), 'code': 'SEED-%04d' % len(self.bookings), 'seeded': True,
                                  'service': e['service'], 'date': e['date'], 'time': e['time'], 'email': e['email'],
                                  'name': 'Existing Customer', 'phone': '+4900000000', 'notes': '', 'option': e['option'],
                                  'attachment_name': None, 'attachment_content': None})
            self.taken.add((e['service'], e['date'], e['time']))
        self.sessions, self.tokens, self.uploads = {}, {}, {}

    def delay(self):
        lo, hi = self.cfg['delay_ms']
        with self.lock:
            value = self.rng.uniform(lo, hi) if self.rng.random() > 0.08 else self.rng.uniform(hi, hi * 2.5)
        time.sleep(value / 1000)

    def times(self, service_id):
        svc = self.services[service_id]
        out, minute = [], svc['open'] * 60
        while minute + svc['step'] <= svc['close'] * 60:
            out.append('%02d:%02d' % divmod(minute, 60))
            minute += svc['step']
        return out

    def bookable(self, date):
        d = datetime.date.fromisoformat(date)
        return (self.today < d <= self.today + datetime.timedelta(days=self.cfg['horizon_days'])
                and d.weekday() not in self.cfg['closed_weekdays'] and date not in self.cfg['holidays'])

    def free_times(self, service_id, date):
        if not self.bookable(date):
            return []
        return [t for t in self.times(service_id) if (service_id, date, t) not in self.taken]

    def month_days(self, service_id, month):
        year, mon = map(int, month.split('-'))
        out = []
        for day in range(1, calendar.monthrange(year, mon)[1] + 1):
            date = '%04d-%02d-%02d' % (year, mon, day)
            if self.free_times(service_id, date):
                out.append(date)
        return out


def validate(data):
    errors = {}
    if len(data.get('name', '').strip()) < 2:
        errors['name'] = 'Please enter your full name.'
    if not EMAIL.match(data.get('email', '')):
        errors['email'] = 'Please enter a valid email address.'
    if not PHONE.match(data.get('phone', '')):
        errors['phone'] = 'Use international format, e.g. +491512345678.'
    if len(data.get('notes', '')) > 200:
        errors['notes'] = 'Notes must be at most 200 characters.'
    return errors


CSS = """
body{font-family:system-ui,sans-serif;background:#f6f7f9;margin:0;color:#222}
.{page}{max-width:760px;margin:24px auto;background:#fff;padding:24px;border:1px solid #ddd;border-radius:8px}
ol.{step}{display:flex;gap:12px;list-style:none;padding:0}ol.{step} li{padding:4px 10px;border-radius:12px;background:#eee}
ol.{step} li[aria-current=step]{background:#2a5bd7;color:#fff}.{field}{margin:10px 0;display:block}.{input}{padding:6px;min-width:260px}
.{btn}{padding:8px 16px;margin-right:8px;cursor:pointer}.{error}{color:#b00020;margin:4px 0}
.{cell}{width:48px;height:40px;margin:2px;cursor:pointer}.{cell}[aria-disabled=true]{opacity:.35;cursor:not-allowed}
.{cell}[aria-selected=true]{background:#2a5bd7;color:#fff}.{slot}{padding:8px 12px;margin:3px;cursor:pointer}
.{slot}[aria-checked=true]{background:#2a5bd7;color:#fff}.{combo}{position:relative;display:inline-block}
.{list}{position:absolute;z-index:5;background:#fff;border:1px solid #888;margin:0;padding:0;list-style:none;min-width:220px}
.{opt}{padding:6px 10px;cursor:pointer}.{opt}:hover{background:#eef}.{nav}{display:flex;align-items:center;gap:12px}
[aria-busy=true]{opacity:.6}
"""

SHELL = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Lakeside Studio</title><style>__CSS__</style></head>
<body>__OPEN__<div class="__page__"><h1>Lakeside Studio</h1><div id="app"></div></div>__CLOSE__
<script>window.APP = __APP__;</script><script>__JS__</script></body></html>"""

LOGIN = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Log in</title><style>__CSS__</style></head>
<body>__OPEN__<div class="__page__"><h1>Lakeside Studio</h1><h2>Log in</h2>__NOTICE__
<form method="post" action="/login">
<input type="hidden" name="csrf_token" value="__TOKEN__"><input type="hidden" name="next" value="__NEXT__">
<label class="__field__">Username <input class="__input__" name="username" type="text" autocomplete="username"></label>
<label class="__field__">Password <input class="__input__" name="password" type="password" autocomplete="current-password"></label>
<button class="__btn__" type="submit">Log in</button></form></div>__CLOSE__</body></html>"""

JS = r"""
(function(){
const A = window.APP, C = A.classes, el = document.getElementById('app');
const S = {step: 0, categories: null, services: null, options: null, category: null, service: null, option: null,
  month: A.today.slice(0, 7), avail: null, date: null, slots: null, time: null, details: {name: '', email: '', phone: '', notes: ''},
  upload: null, uploading: false, errors: {}, banner: '', done: null, submitting: false, open: null};
const MONTHS = A.months, DAYS = A.days, STEPS = A.steps;
async function api(path, opts){
  const resp = await fetch('/' + A.prefix + path, Object.assign({headers: {'X-Nonce': A.nonce, 'Content-Type': 'application/json'}}, opts || {}));
  if (resp.status === 401) { location.href = '/login?expired=1'; throw new Error('expired'); }
  return {status: resp.status, data: await resp.json()};
}
function h(tag, attrs, ...kids){
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})){ if (k === 'class') n.className = v; else if (k.startsWith('on')) n[k] = v; else if (v === true) n.setAttribute(k, ''); else if (v !== false && v != null) n.setAttribute(k, v); }
  kids.flat().forEach(c => n.append(c)); return n;
}
function fmtTime(t){
  if (A.time_format === '24h') return t;
  let [hh, mm] = t.split(':').map(Number); const ap = hh >= 12 ? 'PM' : 'AM'; hh = hh % 12 || 12; return hh + ':' + String(mm).padStart(2, '0') + ' ' + ap;
}
function control(kind, label, items, value, onpick, busy){
  const disabled = busy || items === null;
  if (kind === 'native'){
    const sel = h('select', {class: C.input, 'aria-label': label, disabled: disabled, 'aria-busy': busy ? 'true' : null},
      h('option', {value: ''}, disabled ? 'Loading…' : 'Choose…'), (items || []).map(i => h('option', {value: i.id, selected: i.id === value}, i.name)));
    sel.onchange = () => onpick(sel.value || null); return h('label', {class: C.field}, label + ' ', sel);
  }
  const current = (items || []).find(i => i.id === value);
  const btn = h('button', {type: 'button', role: 'combobox', class: C.btn, 'aria-label': label, 'aria-haspopup': 'listbox', 'aria-expanded': S.open === label ? 'true' : 'false', 'aria-disabled': disabled ? 'true' : null, disabled: disabled, 'aria-busy': busy ? 'true' : null},
    current ? current.name : (disabled ? 'Loading…' : 'Choose…'));
  btn.onclick = () => { S.open = S.open === label ? null : label; render(); };
  const box = h('div', {class: C.combo}, btn);
  if (S.open === label && !disabled){
    const ul = h('ul', {role: 'listbox', 'aria-label': label, class: C.list});
    (items || []).forEach(i => { const li = h('li', {role: 'option', class: C.opt, 'aria-selected': i.id === value ? 'true' : 'false', tabindex: '-1'}, i.name); li.onclick = () => { S.open = null; onpick(i.id); }; ul.append(li); });
    box.append(ul);
  }
  return h('div', {class: C.field}, label + ' ', box);
}
async function loadCategories(){ const r = await api('/categories'); S.categories = r.data.items; render(); }
async function pickCategory(id){ S.category = id; S.service = S.option = null; S.services = S.options = null; S.errors = {}; render(); if (!id) return;
  const r = await api('/services?category=' + id); if (S.category !== id) return; S.services = r.data.items; render(); }
async function pickService(id){ S.service = id; S.option = null; S.options = null; S.date = S.time = S.avail = S.slots = null; S.errors = {}; render(); if (!id) return;
  const r = await api('/options?service=' + id); if (S.service !== id) return; S.options = r.data.items; render(); }
async function loadMonth(){ S.avail = null; render(); const m = S.month, sv = S.service;
  const r = await api('/availability?service=' + sv + '&month=' + m); if (S.month !== m || S.service !== sv) return; S.avail = r.data.days; S.limits = r.data; render(); }
async function loadSlots(){ S.slots = null; render(); const d = S.date, sv = S.service;
  const r = await api('/slots?service=' + sv + '&date=' + d); if (S.date !== d || S.service !== sv) return; S.slots = r.data.slots; render(); }
function go(step){ S.step = step; S.errors = {}; render(); if (step === 1) loadMonth(); if (step === 2) loadSlots(); }
function back(){ go(S.step - 1); }
function nav(next){
  const row = h('div', {}, S.step > 0 ? h('button', {type: 'button', class: C.btn, onclick: back}, 'Back') : '');
  if (next) row.append(h('button', {type: 'button', class: C.btn, onclick: next.fn, disabled: next.disabled, 'aria-disabled': next.disabled ? 'true' : null}, next.label || 'Next'));
  return row;
}
function stepper(){
  return h('ol', {class: C.step, 'data-testid': 'stepper', 'aria-label': 'Progress'}, STEPS.map((s, i) => h('li', {'data-testid': 'wizard-step', 'aria-current': i === S.step ? 'step' : null}, s)));
}
function err(key){ return S.errors[key] ? h('div', {class: C.error, role: 'alert', 'data-testid': 'error-' + key}, S.errors[key]) : ''; }
function viewService(){
  const p = h('div', {class: C.panel});
  p.append(control(A.ui.category, 'Category', S.categories, S.category, pickCategory, false));
  p.append(control(A.ui.service, 'Service', S.category ? S.services : [], S.service, pickService, !!S.category && S.services === null));
  p.append(control(A.ui.option, 'Option', S.service ? S.options : [], S.option, (id) => { S.option = id; render(); }, !!S.service && S.options === null));
  p.append(err('service'));
  p.append(nav({fn: () => { if (!(S.category && S.service && S.option)) { S.errors = {service: 'Please choose a category, a service and an option.'}; render(); } else go(1); }}));
  return p;
}
function viewDate(){
  const [y, m] = S.month.split('-').map(Number), first = new Date(Date.UTC(y, m - 1, 1)), dim = new Date(Date.UTC(y, m, 0)).getUTCDate();
  const lead = (first.getUTCDay() + 6) % 7, offset = A.week_start === 'mon' ? lead : (lead + 1) % 7;
  const order = A.week_start === 'mon' ? DAYS : [DAYS[6]].concat(DAYS.slice(0, 6));
  const limits = S.limits || {};
  const grid = h('div', {role: 'grid', 'aria-label': 'Calendar', 'aria-busy': S.avail === null ? 'true' : null});
  const head = h('div', {role: 'row'}, order.map(d => h('span', {role: 'columnheader', 'aria-label': d}, d.slice(0, 3))));
  grid.append(head);
  let row = h('div', {role: 'row'}); let n = 0;
  for (let i = 0; i < offset; i++){ row.append(h('span', {role: 'gridcell', 'aria-hidden': 'true'}, '')); n++; }
  for (let d = 1; d <= dim; d++){
    const iso = S.month + '-' + String(d).padStart(2, '0'), dt = new Date(Date.UTC(y, m - 1, d));
    const ok = S.avail !== null && S.avail.includes(iso);
    const label = DAYS[(dt.getUTCDay() + 6) % 7] + ', ' + d + ' ' + MONTHS[m - 1] + ' ' + y;
    const b = h('button', {type: 'button', role: 'gridcell', class: C.cell, 'aria-label': label, 'aria-disabled': ok ? 'false' : 'true', 'aria-selected': S.date === iso ? 'true' : 'false'}, String(d));
    b.onclick = () => { if (!ok) return; S.date = iso; S.time = null; S.errors = {}; render(); };
    row.append(b); n++;
    if (n % 7 === 0){ grid.append(row); row = h('div', {role: 'row'}); }
  }
  if (n % 7) grid.append(row);
  const prevOk = S.month > A.today.slice(0, 7), nextOk = limits.max_month ? S.month < limits.max_month : false;
  const go2 = (delta) => { const dd = new Date(Date.UTC(y, m - 1 + delta, 1)); S.month = dd.getUTCFullYear() + '-' + String(dd.getUTCMonth() + 1).padStart(2, '0'); loadMonth(); };
  const p = h('div', {class: C.panel}, h('div', {class: C.nav},
    h('button', {type: 'button', class: C.btn, 'aria-label': 'Previous month', disabled: !prevOk, onclick: () => go2(-1)}, '‹'),
    h('strong', {'data-testid': 'calendar-title', 'aria-live': 'polite'}, MONTHS[m - 1] + ' ' + y),
    h('button', {type: 'button', class: C.btn, 'aria-label': 'Next month', disabled: !nextOk, onclick: () => go2(1)}, '›')), grid, err('date'));
  p.append(nav({fn: () => { if (!S.date) { S.errors = {date: 'Please choose a date.'}; render(); } else go(2); }}));
  return p;
}
function viewTime(){
  const grp = h('div', {role: 'radiogroup', 'aria-label': 'Time slots', 'aria-busy': S.slots === null ? 'true' : null});
  (S.slots || []).forEach(s => { const b = h('button', {type: 'button', role: 'radio', class: C.slot, 'aria-checked': S.time === s.time ? 'true' : 'false', disabled: !s.free, 'aria-label': fmtTime(s.time)}, fmtTime(s.time));
    b.onclick = () => { S.time = s.time; S.errors = {}; S.banner = ''; render(); }; grp.append(b); });
  const p = h('div', {class: C.panel}, h('p', {}, 'Date: ' + S.date), banner(), grp, err('time'));
  p.append(nav({fn: () => { if (!S.time) { S.errors = {time: 'Please choose a time.'}; render(); } else go(3); }}));
  return p;
}
function banner(){ return S.banner ? h('div', {class: C.error, role: 'alert', 'data-testid': 'booking-error'}, S.banner) : ''; }
function viewDetails(){
  const D = S.details;
  const mk = {
    name: () => h('label', {class: C.field}, 'Full name ', h('input', {class: C.input, type: 'text', value: D.name, oninput: (e) => { D.name = e.target.value; }})),
    email: () => h('label', {class: C.field}, 'Email ', h('input', {class: C.input, type: 'text', value: D.email, oninput: (e) => { D.email = e.target.value; }})),
    phone: () => h('label', {class: C.field}, 'Phone ', h('input', {class: C.input, type: 'text', value: D.phone, oninput: (e) => { D.phone = e.target.value; }}),
      h('small', {'data-testid': 'phone-hint'}, ' Country code ' + A.country_code + ' – numbers must start with + and the country code, digits only.')),
    notes: () => h('label', {class: C.field}, 'Notes ', h('textarea', {class: C.input, rows: '3', oninput: (e) => { D.notes = e.target.value; }}, D.notes)),
    attachment: () => { const f = h('input', {type: 'file', accept: '.txt', class: C.input}); f.onchange = () => upload(f.files[0]);
      return h('div', {class: C.field}, h('label', {}, 'Attachment (optional) ', f), h('span', {'data-testid': 'upload-status', role: 'status'}, S.uploading ? 'Uploading…' : (S.upload ? 'Uploaded: ' + S.upload.name : ''))); },
  };
  const p = h('div', {class: C.panel});
  A.field_order.forEach(k => { p.append(mk[k]()); if (S.errors[k]) p.append(err(k)); });
  p.append(banner());
  p.append(nav({disabled: S.uploading, fn: () => {
    const e = {}, nm = D.name.trim();
    if (nm.length < 2) e.name = 'Please enter your full name.';
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(D.email)) e.email = 'Please enter a valid email address.';
    if (!/^\+\d{7,15}$/.test(D.phone)) e.phone = 'Use international format, e.g. +491512345678.';
    if (D.notes.length > 200) e.notes = 'Notes must be at most 200 characters.';
    S.errors = e; if (Object.keys(e).length) render(); else go(4); }}));
  return p;
}
async function upload(file){
  if (!file) { S.upload = null; return render(); }
  S.uploading = true; S.upload = null; render(); const text = await file.text();
  const r = await api('/upload?name=' + encodeURIComponent(file.name), {method: 'POST', body: text});
  S.uploading = false; if (r.status === 200) S.upload = {id: r.data.id, name: file.name}; else S.errors = {attachment: r.data.error}; render();
}
function find(list, id){ return (list || []).find(i => i.id === id) || {name: ''}; }
function viewReview(){
  const D = S.details;
  const dl = h('dl', {'data-testid': 'review-summary'});
  [['Category', find(S.categories, S.category).name], ['Service', find(S.services, S.service).name], ['Option', find(S.options, S.option).name], ['Date', S.date], ['Time', fmtTime(S.time)],
   ['Name', D.name.trim()], ['Email', D.email], ['Phone', D.phone], ['Notes', D.notes], ['Attachment', S.upload ? S.upload.name : 'none']].forEach(([k, v]) => { dl.append(h('dt', {}, k), h('dd', {}, v)); });
  const p = h('div', {class: C.panel}, dl, banner());
  p.append(nav({label: 'Confirm booking', disabled: S.submitting, fn: submit}));
  return p;
}
async function submit(){
  S.submitting = true; S.banner = ''; render();
  const D = S.details;
  const r = await api('/bookings', {method: 'POST', body: JSON.stringify({category: S.category, service: S.service, option: S.option, date: S.date, time: S.time, name: D.name, email: D.email, phone: D.phone, notes: D.notes, upload: S.upload ? S.upload.id : null})});
  S.submitting = false;
  if (r.status === 201){ S.done = r.data; history.pushState({}, '', '/confirmation/' + r.data.id); render(); poll(r.data.id); return; }
  if (r.status === 409 && r.data.reason === 'slot'){ S.banner = r.data.error; S.time = null; go(2); return; }
  if (r.status === 422){ S.errors = r.data.fields; S.banner = r.data.error; go(3); return; }
  S.banner = r.data.error; render();
}
async function poll(id){ const r = await api('/bookings/' + id); S.done = r.data; render(); if (!r.data.code) setTimeout(() => poll(id), 150); }
function viewDone(){
  const d = S.done;
  return h('div', {class: C.panel}, h('h2', {}, 'Booking confirmed'),
    h('p', {}, 'Your booking code: ', h('strong', {'data-testid': 'booking-code', 'aria-busy': d.code ? null : 'true'}, d.code || 'Generating…')),
    h('p', {'data-testid': 'confirmation-summary'}, d.summary || ''));
}
function render(){
  el.innerHTML = '';
  if (S.done){ el.append(viewDone()); return; }
  el.append(stepper(), [viewService, viewDate, viewTime, viewDetails, viewReview][S.step]());
}
window.addEventListener('click', (e) => { if (S.open && !e.target.closest('[role=combobox],[role=listbox]')) { S.open = null; render(); } });
render(); loadCategories();
})();
"""


def make_handler(st):
    cfg = st.cfg
    prefix = '/' + cfg['api_prefix']
    classes = {n: cfg['classes'].get(n, 'k-' + n) for n in CLASS_NAMES}
    css = CSS.replace('{', '{{').replace('}', '}}')
    for n in CLASS_NAMES:
        css = css.replace('{{' + n + '}}', classes[n])
    css = css.replace('{{', '{').replace('}}', '}')

    def skin(page):
        page = page.replace('__CSS__', css).replace('__OPEN__', '<div>' * cfg['wrap']).replace('__CLOSE__', '</div>' * cfg['wrap'])
        for n in CLASS_NAMES:
            page = page.replace(f'__{n}__', classes[n])
        return page

    app = {'classes': classes, 'prefix': cfg['api_prefix'], 'nonce': cfg['nonce'], 'today': cfg['today'], 'week_start': cfg['week_start'],
           'time_format': cfg['time_format'], 'ui': cfg['ui'], 'field_order': cfg['field_order'], 'country_code': cfg['country_code'],
           'months': MONTHS, 'days': DAYS, 'steps': STEPS}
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

        def session(self):
            return st.sessions.get(self.cookies().get('sid'))

        def login_page(self, query, error=''):
            pre = self.cookies().get('pre') or secrets.token_hex(8)
            token = secrets.token_hex(12)
            with st.lock:
                st.tokens[token] = pre
            notice = ''
            if error:
                notice = f'<div class="{classes["error"]}" role="alert" data-testid="login-error">{html.escape(error)}</div>'
            elif query.get('expired'):
                notice = '<p role="status" data-testid="login-notice">Your session has expired. Please log in again.</p>'
            nxt = query.get('next', ['/book'])[0]
            if not nxt.startswith('/'):
                nxt = '/book'
            page = skin(LOGIN).replace('__TOKEN__', token).replace('__NOTICE__', notice).replace('__NEXT__', html.escape(nxt))
            self.send(200, page, 'text/html', [('Set-Cookie', f'pre={pre}; Path=/; HttpOnly')])

        def do_GET(self):
            url = urlparse(self.path)
            query = parse_qs(url.query)
            path = url.path
            if path == '/login':
                return self.login_page(query)
            if path == f'/__admin/{cfg["secret"]}/state':
                with st.lock:
                    return self.send(200, {'bookings': st.bookings})
            if path in ('/', '/book') or path.startswith('/confirmation/'):
                if not self.session():
                    return self.redirect('/login?next=' + path)
                return self.send(200, shell, 'text/html')
            if path.startswith(prefix + '/'):
                return self.api('GET', path[len(prefix):], query, b'')
            self.send(404, {'error': 'not found'})

        def do_POST(self):
            url = urlparse(self.path)
            body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
            if url.path == '/login':
                form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
                pre = self.cookies().get('pre')
                with st.lock:
                    valid = st.tokens.pop(form.get('csrf_token'), None) == pre and pre is not None
                if not valid:
                    return self.login_page({}, 'Invalid or expired form token. Please try again.')
                if not any(u['username'] == form.get('username') and u['password'] == form.get('password') for u in cfg['users']):
                    return self.login_page({}, 'Invalid username or password.')
                sid = secrets.token_hex(16)
                with st.lock:
                    st.sessions[sid] = {'count': 0}
                nxt = form.get('next') or '/book'
                return self.redirect(nxt if nxt.startswith('/') else '/book', [('Set-Cookie', f'sid={sid}; Path=/; HttpOnly')])
            if url.path.startswith(prefix + '/'):
                return self.api('POST', url.path[len(prefix):], parse_qs(url.query), body)
            self.send(404, {'error': 'not found'})

        def api(self, method, path, query, body):
            sess = self.session()
            if not sess or self.headers.get('X-Nonce') != cfg['nonce']:
                return self.send(401, {'error': 'not logged in'})
            polling = method == 'GET' and path.startswith('/bookings/')
            with st.lock:
                sess['count'] += 0 if polling else 1
                if cfg['session_requests'] and sess['count'] > cfg['session_requests']:
                    st.sessions.pop(self.cookies().get('sid'), None)
                    return self.send(401, {'error': 'session expired'})
            st.delay()
            q = lambda k: query.get(k, [''])[0]
            parts = path.strip('/').split('/')
            if method == 'GET':
                if parts == ['categories']:
                    return self.send(200, {'items': [{'id': c['id'], 'name': c['name']} for c in cfg['catalog']]})
                if parts == ['services']:
                    cat = next((c for c in cfg['catalog'] if c['id'] == q('category')), None)
                    return self.send(200, {'items': [{'id': s['id'], 'name': s['name']} for s in cat['services']] if cat else []})
                if parts == ['options']:
                    svc = st.services.get(q('service'))
                    return self.send(200, {'items': [{'id': o['id'], 'name': o['name']} for o in svc['options']] if svc else []})
                if parts == ['availability'] and q('service') in st.services:
                    horizon = st.today + datetime.timedelta(days=cfg['horizon_days'])
                    with st.lock:
                        days = st.month_days(q('service'), q('month'))
                    return self.send(200, {'days': days, 'max_month': horizon.strftime('%Y-%m')})
                if parts == ['slots'] and q('service') in st.services:
                    with st.lock:
                        free = set(st.free_times(q('service'), q('date')))
                        slots = [{'time': t, 'free': t in free} for t in st.times(q('service'))] if st.bookable(q('date')) else []
                    return self.send(200, {'slots': slots})
                if len(parts) == 2 and parts[0] == 'bookings':
                    with st.lock:
                        b = next((x for x in st.bookings if x['id'] == parts[1]), None)
                        if not b:
                            return self.send(404, {'error': 'unknown booking'})
                        ready = time.time() >= b['ready_at'] if 'ready_at' in b else True
                        return self.send(200, {'id': b['id'], 'code': b['code'] if ready else None,
                                               'summary': f"{b['service']} on {b['date']} at {b['time']}"})
            if method == 'POST' and parts == ['upload']:
                name, text = q('name'), body.decode('utf-8', 'replace')
                if not name.endswith('.txt') or len(body) > 4096:
                    return self.send(400, {'error': 'Only .txt files up to 4 KB are accepted.'})
                uid = secrets.token_hex(6)
                with st.lock:
                    st.uploads[uid] = (name, text)
                time.sleep(0.2)
                return self.send(200, {'id': uid})
            if method == 'POST' and parts == ['bookings']:
                return self.create(json.loads(body or b'{}'))
            self.send(404, {'error': 'not found'})

        def create(self, data):
            fields = validate(data)
            svc = st.services.get(data.get('service'))
            if fields or not svc or data.get('option') not in [o['id'] for o in svc['options']]:
                return self.send(422, {'error': 'Please correct the highlighted fields.', 'fields': fields})
            key = (data['service'], data['date'], data['time'])
            with st.lock:
                if any(b['email'] == data['email'] and b['date'] == data['date'] for b in st.bookings):
                    return self.send(409, {'error': 'You already have a booking on this date.', 'reason': 'duplicate'})
                if key in st.steal and key not in st.stolen:
                    st.stolen.add(key)
                    st.taken.add(key)
                if key in st.taken or not st.bookable(data['date']) or data['time'] not in st.times(data['service']):
                    return self.send(409, {'error': 'That time slot is no longer available. Please choose another.', 'reason': 'slot'})
                upload = st.uploads.get(data.get('upload')) if data.get('upload') else None
                n = len(st.bookings)
                code = 'BK-' + hashlib.sha256(f'{cfg["seed"]}:{n}:{data["email"]}'.encode()).hexdigest()[:6].upper()
                booking = {'id': 'b%d' % n, 'code': code, 'seeded': False, 'service': svc['name'], 'category': st.service_category[svc['id']]['name'],
                           'option': next(o['name'] for o in svc['options'] if o['id'] == data['option']), 'date': data['date'],
                           'time': data['time'], 'name': data['name'], 'email': data['email'], 'phone': data['phone'],
                           'notes': data['notes'], 'attachment_name': upload[0] if upload else None,
                           'attachment_content': upload[1] if upload else None, 'ready_at': time.time() + st.rng.uniform(0.2, 0.9)}
                st.bookings.append(booking)
                st.taken.add(key)
            return self.send(201, {'id': booking['id']})

    return Handler


def main(config):
    st = Store(config)
    server = ThreadingHTTPServer(('127.0.0.1', int(config.get('port', 8001))), make_handler(st))
    server.daemon_threads = True
    print('READY', server.server_address[1], flush=True)
    server.serve_forever()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8001)
    parser.add_argument('--config', default=None)
    args = parser.parse_args()
    cfg = json.load(open(args.config or __file__.rsplit('/', 1)[0] + '/config.json'))
    cfg['port'] = args.port
    main(cfg)
