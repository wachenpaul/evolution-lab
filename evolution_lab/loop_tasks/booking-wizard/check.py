"""Hidden check for booking-wizard: hidden app variants, a model of the booking rules and the expected server state."""
import copy
import datetime
import json
from pathlib import Path
import random

HERE = Path(__file__).resolve().parent
CATEGORIES = {
    'Hair': {'Haircut': ['Short hair', 'Long hair'], 'Colouring': ['Full colour', 'Highlights', 'Toner'], 'Styling': ['Updo', 'Blow-dry']},
    'Massage': {'Swedish massage': ['30 min', '60 min', '90 min'], 'Deep tissue': ['45 min', '60 min'], 'Hot stone': ['60 min']},
    'Nails': {'Manicure': ['Classic', 'Gel'], 'Pedicure': ['Classic', 'Spa'], 'Nail art': ['Simple', 'Detailed']},
    'Wellness': {'Sauna session': ['1 person', '2 people'], 'Yoga class': ['Beginner', 'Advanced'], 'Float tank': ['60 min']},
    'Coaching': {'Career talk': ['Intro', 'Deep dive'], 'Fitness plan': ['Starter', 'Pro', 'Team']},
}
FIRST = ['Anna', 'Jonas', 'María', 'Li', "Seán", 'Priya', 'Tomás', 'Élodie', 'Noah', 'Freya', 'Omar', 'Zoë']
LAST = ['Schmidt', 'Müller-Lang', "O'Brien", 'Nguyen', 'García', 'Kowalski', 'de Vries', 'Andersson', 'Rossi']
NOTES = ['Please use the side entrance.', 'Allergic to nuts; no scented products please.', 'First visit.', '', '',
         'Running ten minutes late is possible.', 'Bring my own towel – thanks!']
COUNTRY = ['+49', '+44', '+31', '+1', '+353', '+43']
FIELDS = ['category', 'service', 'option', 'date', 'time', 'name', 'email', 'phone', 'notes', 'attachment_name', 'attachment_content']


def collapse(text):
    return ' '.join(text.split())


def normalize_phone(raw, code):
    digits = ''.join(ch for ch in raw if ch not in ' -.()')
    if digits.startswith('00'):
        return '+' + digits[2:]
    if digits.startswith('0'):
        return code + digits[1:]
    return digits if digits.startswith('+') else '+' + digits


def normalize(req, code):
    notes = req['notes'].strip()
    return {'name': collapse(req['name']), 'email': req['email'].strip().lower(), 'phone': normalize_phone(req['phone'], code),
            'notes': notes[:200]}


def times_for(svc):
    out, minute = [], svc['open'] * 60
    while minute + svc['step'] <= svc['close'] * 60:
        out.append('%02d:%02d' % divmod(minute, 60))
        minute += svc['step']
    return out


def make_config(rng, n_services_hint=None, horizon=None, closed=None, today=None):
    cats = rng.sample(sorted(CATEGORIES), rng.randint(2, 3))
    catalog, sid = [], 0
    for ci, cat in enumerate(cats):
        services = []
        for name in rng.sample(sorted(CATEGORIES[cat]), min(len(CATEGORIES[cat]), rng.randint(2, 3))):
            sid += 1
            services.append({'id': f's{rng.randint(10, 99)}x{sid}', 'name': name, 'open': rng.choice([8, 9, 10]), 'close': rng.choice([16, 17, 18]),
                             'step': rng.choice([30, 30, 45, 60]),
                             'options': [{'id': f'o{rng.randint(100, 999)}y{i}', 'name': o} for i, o in enumerate(CATEGORIES[cat][name])]})
        catalog.append({'id': f'c{rng.randint(1, 99)}z{ci}', 'name': cat, 'services': services})
    today = today or (datetime.date(2026, 1, 1) + datetime.timedelta(days=rng.randint(0, 600)))
    horizon = horizon or rng.randint(50, 85)
    classes = {n: ''.join(rng.choice('abcdefghjkmnpqrstuvwxyz') for _ in range(rng.randint(5, 8))) for n in
               ['page', 'step', 'panel', 'field', 'input', 'btn', 'cell', 'slot', 'error', 'combo', 'list', 'opt', 'nav']}
    order = ['name', 'email', 'phone', 'notes', 'attachment']
    rng.shuffle(order)
    holidays = [(today + datetime.timedelta(days=rng.randint(2, horizon))).isoformat() for _ in range(rng.randint(1, 4))]
    return {'seed': rng.randint(1, 10 ** 9), 'secret': '%032x' % rng.getrandbits(128), 'nonce': '%016x' % rng.getrandbits(64),
            'api_prefix': 'a' + '%08x' % rng.getrandbits(32), 'delay_ms': [10, rng.choice([60, 120, 200])], 'today': today.isoformat(),
            'horizon_days': horizon, 'week_start': rng.choice(['mon', 'sun']), 'time_format': rng.choice(['24h', '12h']),
            'country_code': rng.choice(COUNTRY), 'session_requests': rng.choice([0, 0, 24, 36]),
            'users': [{'username': 'u' + str(rng.randint(100, 999)), 'password': 'p%06x' % rng.getrandbits(24)}],
            'closed_weekdays': closed if closed is not None else rng.choice([[5, 6], [6, 0], [6], [0, 5]]), 'holidays': holidays,
            'catalog': catalog, 'booked': [], 'steal': [], 'existing': [],
            'ui': {k: rng.choice(['native', 'custom']) for k in ('category', 'service', 'option')},
            'field_order': order, 'classes': classes, 'wrap': rng.randint(0, 5)}


class Model:
    """Independent model of the booking rules described in the statement."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.today = datetime.date.fromisoformat(cfg['today'])
        self.taken = {(b['service'], b['date'], b['time']) for b in cfg['booked'] + cfg['existing']}
        self.steal = {(s['service'], s['date'], s['time']) for s in cfg['steal']}
        self.stolen = set()
        self.made = [(e['email'], e['date']) for e in cfg['existing']]
        self.svc = {s['id']: s for c in cfg['catalog'] for s in c['services']}

    def open_dates(self):
        for i in range(1, self.cfg['horizon_days'] + 1):
            d = self.today + datetime.timedelta(days=i)
            if d.weekday() not in self.cfg['closed_weekdays'] and d.isoformat() not in self.cfg['holidays']:
                yield d.isoformat()

    def earliest(self, sid, date, time):
        for d in self.open_dates():
            if d < date:
                continue
            for t in times_for(self.svc[sid]):
                if (d, t) >= (date, time) and (sid, d, t) not in self.taken:
                    return d, t
        return None

    def book(self, sid, date, time, email):
        while True:
            slot = self.earliest(sid, date, time)
            if slot is None:
                return 'unavailable', None
            d, t = slot
            if (email, d) in self.made:
                return 'rejected', None
            if (sid, d, t) in self.steal and (sid, d, t) not in self.stolen:
                self.stolen.add((sid, d, t))
                self.taken.add((sid, d, t))
                continue
            self.taken.add((sid, d, t))
            self.made.append((email, d))
            return 'booked', slot


def lookup(cfg, req):
    for c in cfg['catalog']:
        if c['name'] == req['category']:
            for s in c['services']:
                if s['name'] == req['service']:
                    return s
    raise KeyError(req)


def make_requests(rng, cfg, count, stress=0.5, long_notes=0.2, attachments=0.4):
    today = datetime.date.fromisoformat(cfg['today'])
    reqs, emails = [], []
    all_services = [(c, s) for c in cfg['catalog'] for s in c['services']]
    model = Model(cfg)
    for i in range(count):
        c, s = rng.choice(all_services)
        dates = list(model.open_dates())
        date = rng.choice(dates[:5] if rng.random() < 0.4 else dates)
        if rng.random() < 0.1:
            date = (datetime.date.fromisoformat(date) + datetime.timedelta(days=rng.randint(1, 2))).isoformat()
        times = times_for(s)
        time = rng.choice(times)
        if rng.random() < 0.12:
            time = '%02d:%02d' % (rng.randint(s['open'], s['close'] - 1), rng.choice([5, 10, 20, 40, 50]))
        first, last = rng.choice(FIRST), rng.choice(LAST)
        email = f'{first}.{last}'.lower().replace("'", '').replace(' ', '') + str(rng.randint(1, 99)) + rng.choice(['@example.com', '@mail.test', '@corp.example.org'])
        if emails and rng.random() < 0.18:
            email = rng.choice(emails)
        emails.append(email)
        national = ''.join(rng.choice('0123456789') for _ in range(rng.randint(8, 10)))
        phone = rng.choice([
            lambda: '0' + national[:3] + ' ' + national[3:] if national[0] != '0' else '0' + national[1:],
            lambda: '(0' + national[:3] + ') ' + national[3:6] + '-' + national[6:],
            lambda: '00' + cfg['country_code'][1:] + ' ' + national[:3] + ' ' + national[3:],
            lambda: cfg['country_code'] + ' ' + national[:2] + '.' + national[2:],
            lambda: cfg['country_code'] + national,
        ])()
        notes = rng.choice(NOTES)
        if rng.random() < long_notes:
            notes = ('  ' + ' '.join(rng.choice(['alpha', 'beta', 'gamma', 'delta', 'café', 'zebra']) for _ in range(rng.randint(40, 60))) + '  ')
        if rng.random() < 0.1:
            notes = 'Line one\nLine two – über'
        req = {'ref': f'r{i + 1}', 'category': c['name'], 'service': s['name'], 'option': rng.choice(s['options'])['name'], 'date': date,
               'time': time, 'name': rng.choice(['', ' ']) + f'{first} {rng.choice(["", " "])}{last} ',
               'email': rng.choice(['', ' ']) + (email.title() if rng.random() < 0.4 else email) + rng.choice(['', ' ']),
               'phone': phone, 'notes': notes, 'attachment': None}
        if rng.random() < attachments:
            text = '\n'.join(f'Item {j}: {rng.choice(["towel", "müsli", "café", "oil"])}' for j in range(rng.randint(1, 8)))
            req['attachment'] = {'filename': f'info-{rng.randint(1, 999)}.txt', 'content': text + rng.choice(['', '\n'])}
        reqs.append(req)
    return reqs


def add_conflicts(rng, cfg, reqs, taken_share=0.3, steal_share=0.45, chain=0.25, full_days=1, existing=1):
    """Take some requested slots in advance, make others disappear on first submit, fill whole days, seed duplicates."""
    model = Model(cfg)
    for req in reqs:
        svc = lookup(cfg, req)
        roll = rng.random()
        times = times_for(svc)
        start = next((t for t in times if t >= req['time']), None)
        if start is None:
            continue
        if roll < taken_share:
            cfg['booked'].append({'service': svc['id'], 'date': req['date'], 'time': start})
        elif roll < taken_share + steal_share:
            cfg['steal'].append({'service': svc['id'], 'date': req['date'], 'time': start})
            if rng.random() < chain and times.index(start) + 1 < len(times):
                cfg['steal'].append({'service': svc['id'], 'date': req['date'], 'time': times[times.index(start) + 1]})
    for _ in range(full_days):
        req = rng.choice(reqs)
        svc = lookup(cfg, req)
        cfg['booked'] += [{'service': svc['id'], 'date': req['date'], 'time': t} for t in times_for(svc)]
    for _ in range(existing):
        req = rng.choice(reqs)
        svc = lookup(cfg, req)
        date = req['date']
        cfg['existing'].append({'service': svc['id'], 'date': date, 'time': times_for(svc)[0], 'email': req['email'].strip().lower(),
                                'option': svc['options'][0]['name']})
    for row in cfg['booked']:
        row['time'] = row['time']
    cfg['booked'] = [dict(t) for t in {tuple(sorted(b.items())): b for b in cfg['booked']}.values()]


def expected_for(cfg, reqs):
    model = Model(cfg)
    bookings, results = [], {}
    for req in reqs:
        svc = lookup(cfg, req)
        norm = normalize(req, cfg['country_code'])
        status, slot = model.book(svc['id'], req['date'], req['time'], norm['email'])
        if status == 'booked':
            att = req['attachment']
            bookings.append({'category': req['category'], 'service': req['service'], 'option': req['option'], 'date': slot[0], 'time': slot[1],
                             **norm, 'attachment_name': att['filename'] if att else None,
                             'attachment_content': att['content'] if att else None})
            results[req['ref']] = {'status': status, 'date': slot[0], 'time': slot[1], 'index': len(bookings) - 1}
        else:
            results[req['ref']] = {'status': status, 'date': None, 'time': None, 'index': None}
    return {'bookings': bookings, 'results': results}


def build(rng):
    assets = {'server.py': (HERE / 'repo' / 'site' / 'server.py').read_bytes()}
    cases, expected = [], {}

    def add(name, count=4, conflicts=None, mutate=None, **kw):
        cfg = make_config(rng, **kw)
        reqs = make_requests(rng, cfg, count)
        if mutate:
            mutate(cfg, reqs)
        add_conflicts(rng, cfg, reqs, **(conflicts if conflicts is not None else {}))
        payload = {'config': cfg, 'requests': {'username': cfg['users'][0]['username'], 'password': cfg['users'][0]['password'],
                                               'bookings': reqs}}
        assets[f'variants/{name}.json'] = json.dumps(payload).encode()
        cases.append({'name': name, 'variant': f'variants/{name}.json'})
        expected[name] = expected_for(cfg, reqs)

    def widgets(kind, order=None):
        def apply(cfg, reqs):
            cfg['ui'] = {k: kind for k in cfg['ui']}
            if order:
                cfg['field_order'] = order
        return apply

    def tweak(**changes):
        def apply(cfg, reqs):
            cfg.update(changes)
        return apply

    quiet = {'taken_share': 0.0, 'steal_share': 0.0, 'full_days': 0, 'existing': 0}
    for i in range(3):
        add(f'plain-flow-{i}', count=3, conflicts=quiet, mutate=widgets(['native', 'custom', 'native'][i]))
    for i in range(3):
        add(f'all-custom-widgets-{i}', count=4, mutate=widgets('custom'))
    for i in range(4):
        add(f'slot-taken-between-load-and-submit-{i}', count=4, conflicts={'taken_share': 0.1, 'steal_share': 0.7, 'chain': 0.4, 'existing': 0})
    for i in range(3):
        add(f'chained-slot-losses-{i}', count=3, conflicts={'taken_share': 0.0, 'steal_share': 1.0, 'chain': 0.9, 'existing': 0, 'full_days': 0})
    for i in range(3):
        add(f'preoccupied-slots-and-full-days-{i}', count=4, conflicts={'taken_share': 0.6, 'steal_share': 0.2, 'full_days': 2, 'existing': 0})
    for i in range(3):
        add(f'duplicate-booking-rejections-{i}', count=5, conflicts={'taken_share': 0.2, 'steal_share': 0.3, 'existing': 2})
    for i in range(3):
        add(f'session-expires-mid-run-{i}', count=5, mutate=tweak(session_requests=[18, 27, 40][i]))
    add('twelve-hour-clock-sunday-weeks', count=4, mutate=tweak(time_format='12h', week_start='sun'))
    add('twenty-four-hour-clock-monday-weeks', count=4, mutate=tweak(time_format='24h', week_start='mon'))
    add('slow-network', count=2, mutate=tweak(delay_ms=[400, 1100]))
    add('every-booking-has-attachment', count=4, mutate=lambda cfg, reqs: [r.update(attachment={'filename': f'doc-{i}.txt', 'content': f'Allergies: none\nRef {i} – café\n'}) for i, r in enumerate(reqs)])
    add('long-notes-and-messy-fields', count=4, mutate=lambda cfg, reqs: [r.update(notes=' ' + 'x' * 190 + ' end of the notes field ' + 'y' * 20 + ' ') for r in reqs[:2]])

    def far_dates(cfg, reqs):
        cfg['horizon_days'] = 84
        today = datetime.date.fromisoformat(cfg['today'])
        for i, r in enumerate(reqs):
            r['date'] = (today + datetime.timedelta(days=60 + 8 * i)).isoformat()

    add('requests-two-months-ahead', count=3, mutate=far_dates)

    def horizon_edge(cfg, reqs):
        cfg['horizon_days'] = 12
        cfg['closed_weekdays'] = [6]
        cfg['holidays'] = []
        today = datetime.date.fromisoformat(cfg['today'])
        for r in reqs:
            r['date'] = (today + datetime.timedelta(days=12)).isoformat()
            r['time'] = '17:59'
            r['email'] = f'late{r["ref"]}@example.com'
        reqs[0]['time'] = '08:00'

    add('requests-at-end-of-horizon-unavailable', count=3, conflicts=quiet, mutate=horizon_edge)

    def closed_days(cfg, reqs):
        today = datetime.date.fromisoformat(cfg['today'])
        for r in reqs:
            d = today + datetime.timedelta(days=3)
            while d.weekday() not in cfg['closed_weekdays']:
                d += datetime.timedelta(days=1)
            r['date'] = d.isoformat()
            r['time'] = '23:30' if r['ref'] == 'r2' else r['time']

    add('requests-on-closed-days', count=3, mutate=closed_days)
    add('five-bookings-same-service-collide', count=5, conflicts={'taken_share': 0.2, 'steal_share': 0.3, 'full_days': 1, 'existing': 1},
        mutate=lambda cfg, reqs: [r.update(category=reqs[0]['category'], service=reqs[0]['service'], option=reqs[0]['option'], date=reqs[0]['date'],
                                           time=reqs[0]['time']) for r in reqs])
    return cases, expected, assets


def compare(case, obs, expected):
    if obs.get('timed_out'):
        return 'timeout: the script did not finish within the time limit'
    if obs.get('exit_code') != 0:
        return f'crash: exit code {obs.get("exit_code")}; {str(obs.get("stderr", ""))[-160:]}'
    state = obs.get('state')
    if state is None:
        return 'no-state: server state could not be read'
    got = [b for b in state if not b.get('seeded')]
    want = expected['bookings']
    problems = []
    if len(got) != len(want):
        problems.append(f'booking-count: server holds {len(got)} bookings, expected {len(want)}')
    else:
        bad = set()
        for g, w in zip(got, want):
            bad.update(f for f in FIELDS if g.get(f) != w[f])
        if bad:
            groups = {'slot': {'date', 'time'}, 'service': {'category', 'service', 'option'}, 'contact': {'name', 'email', 'phone', 'notes'},
                      'attachment': {'attachment_name', 'attachment_content'}}
            kinds = sorted(k for k, v in groups.items() if bad & v)
            problems.append(f'booking-fields-{"+".join(kinds)}: {len(bad)} field kinds differ ({", ".join(sorted(bad))})')
    out = obs.get('output')
    if not isinstance(out, dict):
        problems.append(f'output: {obs.get("problem", "result file missing or not an object")}')
    else:
        kinds = set()
        for ref, w in expected['results'].items():
            o = out.get(ref)
            if not isinstance(o, dict) or o.get('status') != w['status']:
                kinds.add('status')
                continue
            if w['status'] == 'booked':
                if (o.get('date'), o.get('time')) != (w['date'], w['time']):
                    kinds.add('slot')
                idx = w['index']
                if idx >= len(got) or o.get('code') != got[idx].get('code') or not isinstance(o.get('code'), str):
                    kinds.add('code')
            elif o.get('code') is not None or o.get('date') is not None or o.get('time') is not None:
                kinds.add('non-booked-fields')
        if set(out) - set(expected['results']):
            kinds.add('extra-refs')
        if kinds:
            problems.append(f'output-{"+".join(sorted(kinds))}: result file differs from what the server holds')
    return '; '.join(problems) if problems else None
