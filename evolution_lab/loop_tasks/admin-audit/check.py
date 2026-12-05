"""Hidden check for admin-audit: hidden dashboard variants and the expected audit report."""
import datetime
import json
from pathlib import Path
import random

HERE = Path(__file__).resolve().parent
FIRST = ['Anna', 'Jonas', 'María', 'Li', 'Seán', 'Priya', 'Tomás', 'Élodie', 'Noah', 'Freya', 'Omar', 'Zoë', 'Kenji', 'Amara', 'Lukas', 'Ines']
LAST = ['Schmidt', 'Müller', "O'Brien", 'Nguyen', 'García', 'Kowalski', 'de Vries', 'Andersson', 'Rossi', 'Okafor', 'Tanaka', 'Haddad']
ROLES = ['admin', 'editor', 'viewer', 'billing', 'support']
STATUSES = ['active', 'suspended', 'invited']
KEYNAMES = ['CI deploy', 'Backup job', 'Metrics export', 'Staging bot', 'Zapier', 'Data sync', 'Nightly report', 'Mobile app']
ISO = '%Y-%m-%dT%H:%M:%SZ'


def ts(dt):
    return dt.strftime(ISO)


def gen_users(rng, n, as_of):
    base = datetime.datetime.combine(as_of, datetime.time(12, 0))
    users, names = [], set()
    ids = set()
    while len(users) < n:
        first, last = rng.choice(FIRST), rng.choice(LAST)
        username = (first + '.' + last).lower().replace("'", '').replace(' ', '')
        username = ''.join(c for c in username if c.isascii())
        if rng.random() < 0.7 or username in names:
            username += str(rng.randint(1, 99))
        if username in names:
            continue
        names.add(username)
        uid = 'u-%05x' % rng.randint(0, 0xfffff)
        if uid in ids:
            continue
        ids.add(uid)
        role = rng.choices(ROLES, [18, 25, 30, 12, 15])[0]
        if len(users) < 4:
            role = 'admin'
        status = rng.choices(STATUSES, [70, 15, 15])[0]
        created = base - datetime.timedelta(days=rng.randint(400, 1200), seconds=rng.randint(0, 86399))
        login = None
        if not (status == 'invited' and rng.random() < 0.85) and rng.random() > 0.05:
            login = base - datetime.timedelta(days=rng.choice([rng.randint(0, 60), rng.randint(0, 400)]), seconds=rng.randint(-43000, 43000))
        users.append({'id': uid, 'name': f'{first} {last}', 'username': username, 'email': f'{username}@{rng.choice(["acme.example", "mail.test", "corp.example.org"])}',
                      'role': role, 'status': status, 'last_login': ts(login) if login else None, 'created_at': ts(created),
                      'mfa': rng.random() < 0.55, 'password_changed': ts(created + datetime.timedelta(days=rng.randint(1, 300))), 'keys': [], 'log': []})
    admins = [u['username'] for u in users if u['role'] == 'admin']
    key_ids = set()
    for u in users:
        used = set()

        def event(when, actor, action, detail):
            while when in used:
                when += datetime.timedelta(seconds=1)
            used.add(when)
            u['log'].append({'ts': ts(when), 'actor': actor, 'action': action, 'detail': detail})
            return when

        for _ in range(rng.randint(3, 22)):
            event(base - datetime.timedelta(days=rng.randint(0, 380), seconds=rng.randint(0, 86399)), u['username'], 'auth.login', f'Signed in from 10.{rng.randint(0, 9)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}')
        for _ in range(rng.randint(0, 3)):
            event(base - datetime.timedelta(days=rng.randint(0, 380), seconds=rng.randint(0, 86399)), rng.choice(admins), 'user.role_changed', f'Role changed to {rng.choice(ROLES)}')
        for _ in range(rng.randint(0, 2)):
            event(base - datetime.timedelta(days=rng.randint(0, 380), seconds=rng.randint(0, 86399)), rng.choice(admins), 'user.password_reset', 'Password reset')
        for _ in range(rng.randint(0, 2)):
            on = rng.random() < 0.5
            event(base - datetime.timedelta(days=rng.randint(0, 380), seconds=rng.randint(0, 86399)), rng.choice(admins + [u['username']]),
                  'user.mfa_enabled' if on else 'user.mfa_disabled', 'Two-factor authentication ' + ('enabled' if on else 'disabled'))
        for _ in range(rng.choices([0, 1, 2, 3, 4], [30, 30, 20, 12, 8])[0]):
            kid = 'ak_%04x' % rng.randint(0, 0xffff)
            while kid in key_ids:
                kid = 'ak_%04x' % rng.randint(0, 0xffff)
            key_ids.add(kid)
            name = rng.choice(KEYNAMES)
            creator = u['username'] if rng.random() < 0.4 else rng.choice([a for a in admins if a != u['username']] or admins)
            when = event(base - datetime.timedelta(days=rng.randint(1, 360), seconds=rng.randint(0, 86399)), creator, 'api_key.created', f'Created API key {kid} ({name})')
            status = 'active' if rng.random() < 0.65 else 'revoked'
            if status == 'revoked':
                event(when + datetime.timedelta(days=rng.randint(1, 30), seconds=rng.randint(0, 86399)), rng.choice(admins + [u['username']]), 'api_key.revoked', f'Revoked API key {kid}')
            u['keys'].append({'id': kid, 'name': name, 'status': 'Active' if status == 'active' else 'Revoked', 'created_at': ts(when)})
        u['keys'].sort(key=lambda k: k['id'])
    return users


def days_inactive(user, as_of):
    if user['last_login'] is None:
        return None
    return (as_of - datetime.datetime.strptime(user['last_login'], ISO).date()).days


def creator_of(user, key):
    needle = f'Created API key {key["id"]} '
    for e in user['log']:
        if e['action'] == 'api_key.created' and e['detail'].startswith(needle):
            return e['actor']
    raise KeyError(key)


def table_level(user, crit, as_of):
    if crit.get('roles') is not None and user['role'] not in crit['roles']:
        return False
    if crit.get('statuses') is not None and user['status'] not in crit['statuses']:
        return False
    if crit.get('inactive_days') is not None:
        d = days_inactive(user, as_of)
        if d is not None and not d > crit['inactive_days']:
            return False
    return True


def matches(user, crit, as_of):
    if not table_level(user, crit, as_of):
        return False
    if crit.get('mfa_enabled') is not None and user['mfa'] != crit['mfa_enabled']:
        return False
    if crit.get('api_key_created_by_other') is not None:
        other = any(k['status'] == 'Active' and creator_of(user, k) != user['username'] for k in user['keys'])
        if other != crit['api_key_created_by_other']:
            return False
    return True


def report(users, crit, as_of):
    out = []
    for u in sorted(users, key=lambda x: x['id']):
        if matches(u, crit, as_of):
            out.append({'id': u['id'], 'name': u['name'], 'username': u['username'], 'email': u['email'], 'role': u['role'], 'status': u['status'],
                        'last_login': u['last_login'], 'mfa_enabled': u['mfa'],
                        'api_keys': [{'id': k['id'], 'name': k['name'], 'status': k['status'].lower(), 'created_at': k['created_at'],
                                      'created_by': creator_of(u, k)} for k in sorted(u['keys'], key=lambda k: k['id'])]})
    return {'as_of': as_of.isoformat(), 'total_users': len(users), 'matches': out}


def make_cfg(rng, users, as_of, **kw):
    cfg = {'seed': rng.randint(1, 10 ** 9), 'nonce': '%016x' % rng.getrandbits(64), 'api_prefix': 'a' + '%08x' % rng.getrandbits(32),
           'delay_ms': [5, rng.choice([40, 80, 140])], 'as_of': as_of.isoformat(), 'tz_offset_min': rng.choice([-480, -300, 0, 60, 120, 330, 345, 600]),
           'users': users, 'per_page': rng.choice([10, 12, 15, 25]), 'log_page': rng.choice([5, 8, 10]), 'session_requests': 0,
           'rate_limit': {'max': 0, 'window': 1.0, 'retry_after': 1},
           'users_creds': [{'username': 'au' + str(rng.randint(100, 999)), 'password': 'p%06x' % rng.getrandbits(24)}],
           'classes': {n: ''.join(rng.choice('abcdefghjkmnpqrstuvwxyz') for _ in range(rng.randint(5, 8))) for n in
                       ['page', 'nav', 'table', 'row', 'cell', 'btn', 'combo', 'list', 'opt', 'tab', 'panel', 'toast', 'field', 'error']},
           'wrap': rng.randint(0, 4),
           'state_keys': {k: ''.join(rng.choice('abcdefghjkmnpqrstuvwxyz') for _ in range(3)) for k in ('role', 'status', 'q', 'sort', 'dir', 'page')}}
    cfg.update(kw)
    return cfg


def pick_criteria(rng, users, as_of, shape, max_survivors=16, max_matches=11, allow_empty=False):
    for _ in range(400):
        crit = {'roles': None, 'statuses': None, 'inactive_days': None, 'mfa_enabled': None, 'api_key_created_by_other': None}
        if 'roles' in shape:
            crit['roles'] = rng.sample(ROLES, rng.randint(1, 2))
        if 'status' in shape:
            crit['statuses'] = rng.sample(STATUSES, rng.randint(1, 2))
        if 'inactive' in shape:
            crit['inactive_days'] = rng.choice([14, 30, 45, 60, 90, 120, 180, 270, 330, 365, 390])
        if 'mfa' in shape:
            crit['mfa_enabled'] = rng.choice([False, False, True])
        if 'keys' in shape:
            crit['api_key_created_by_other'] = rng.choice([True, True, False])
        survivors = [u for u in users if table_level(u, crit, as_of)]
        found = [u for u in users if matches(u, crit, as_of)]
        if len(survivors) <= max_survivors and len(found) <= max_matches and (found or allow_empty) and (not found or not allow_empty or True):
            if allow_empty and found:
                continue
            return crit
    raise RuntimeError('no criteria found for ' + str(shape))


def build(rng):
    assets = {'server.py': (HERE / 'repo' / 'site' / 'server.py').read_bytes()}
    cases, expected = [], {}

    def add(name, shape, n=None, allow_empty=False, edit_users=None, crit=None, **kw):
        for _attempt in range(30):
            as_of = datetime.date(2025, 1, 1) + datetime.timedelta(days=rng.randint(0, 900))
            users = gen_users(rng, n or rng.randint(35, 95), as_of)
            if edit_users:
                edit_users(users, as_of)
            try:
                c = crit or pick_criteria(rng, users, as_of, shape, allow_empty=allow_empty)
                break
            except RuntimeError:
                continue
        else:
            raise RuntimeError(name)
        cfg = make_cfg(rng, users, as_of, **kw)
        payload = {'config': cfg, 'input': {'username': cfg['users_creds'][0]['username'], 'password': cfg['users_creds'][0]['password'], 'criteria': c}}
        assets[f'variants/{name}.json'] = json.dumps(payload).encode()
        cases.append({'name': name, 'variant': f'variants/{name}.json'})
        expected[name] = report(users, c, as_of)

    for i in range(3):
        add(f'inactive-only-{i}', ['inactive'])
    for i in range(2):
        add(f'roles-only-{i}', ['roles'])
    add('status-only', ['status'])
    for i in range(3):
        add(f'roles-and-inactive-{i}', ['roles', 'inactive'])
    for i in range(3):
        add(f'mfa-disabled-with-roles-{i}', ['roles', 'mfa'])
    for i in range(4):
        add(f'key-created-by-other-{i}', ['roles', 'keys'] if i % 2 else ['roles', 'status', 'keys'])
    for i in range(2):
        add(f'keys-and-mfa-{i}', ['roles', 'mfa', 'keys'])
    for i in range(2):
        add(f'all-criteria-{i}', ['roles', 'inactive', 'mfa', 'keys'])
    add('no-user-matches', ['roles', 'inactive', 'mfa'], allow_empty=True)
    add('no-user-matches-keys', ['roles', 'keys', 'status'], allow_empty=True)

    def boundary(users, as_of):
        # last logins exactly at the day limit, one second before/after UTC midnight
        for u, (days, tail) in zip(users[4:10], [(90, '00:00:00'), (90, '23:59:59'), (91, '00:00:01'), (89, '23:59:59'), (91, '23:59:59'), (90, '12:00:00')]):
            u['role'] = 'billing'
            u['last_login'] = (as_of - datetime.timedelta(days=days)).isoformat() + 'T' + tail + 'Z'

    add('inactive-boundary-days', None, n=50, edit_users=boundary, crit={'roles': ['billing'], 'statuses': None, 'inactive_days': 90, 'mfa_enabled': None,
                                                                          'api_key_created_by_other': None}, tz_offset_min=-480)
    add('inactive-boundary-days-east', None, n=50, edit_users=boundary, crit={'roles': ['billing'], 'statuses': None, 'inactive_days': 90, 'mfa_enabled': None,
                                                                               'api_key_created_by_other': None}, tz_offset_min=600)

    def never(users, as_of):
        for u in users[:12]:
            u['role'] = 'support'
        for u in users[:5]:
            u['last_login'] = None
    add('never-logged-in-counts-as-inactive', None, n=45, edit_users=never,
        crit={'roles': ['support'], 'statuses': None, 'inactive_days': 365, 'mfa_enabled': None, 'api_key_created_by_other': None})
    add('long-activity-logs', ['roles', 'keys'], log_page=4)
    add('session-timeout-frequent-0', ['roles', 'mfa'], session_requests=30)
    add('session-timeout-frequent-1', ['roles', 'inactive', 'keys'], session_requests=45)
    add('rate-limit-tight-0', ['roles', 'keys'], rate_limit={'max': 5, 'window': 1.0, 'retry_after': 1})
    add('rate-limit-tight-1', ['roles', 'mfa'], rate_limit={'max': 4, 'window': 1.5, 'retry_after': 2})
    add('rate-limit-and-session-timeout', ['roles', 'mfa', 'keys'], rate_limit={'max': 6, 'window': 1.0, 'retry_after': 1}, session_requests=40)
    add('slow-backend', ['roles', 'mfa'], n=40, delay_ms=[150, 500])
    add('large-directory', ['roles', 'inactive'], n=140, per_page=10)
    return cases, expected, assets


def same(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return sorted(a) == sorted(b) and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def compare(case, obs, expected):
    if obs.get('timed_out'):
        return 'timeout: the script did not finish within the time limit'
    if obs.get('exit_code') != 0:
        return f'crash: exit code {obs.get("exit_code")}; {str(obs.get("stderr", ""))[-160:]}'
    out = obs.get('output')
    if not isinstance(out, dict) or not isinstance(out.get('matches'), list):
        return f'bad-schema: {obs.get("problem", "result file missing or not a report object")}'
    problems = []
    if set(out) != set(expected):
        problems.append('bad-schema: top-level keys differ')
    for key in ('as_of', 'total_users'):
        if not same(out.get(key), expected[key]):
            problems.append(f'wrong-{key.replace("_", "-")}: header field differs')
    got = {m.get('id'): m for m in out['matches'] if isinstance(m, dict)}
    want = {m['id']: m for m in expected['matches']}
    missing, extra = sorted(set(want) - set(got)), sorted(set(got) - set(want))
    if missing:
        problems.append(f'missing-users: {len(missing)} of {len(want)} matching users missing')
    if extra:
        problems.append(f'extra-users: {len(extra)} users reported that do not match')
    fields = set()
    for uid in set(want) & set(got):
        g, w = got[uid], want[uid]
        for k in w:
            if k == 'api_keys':
                if not isinstance(g.get(k), list) or [x.get('id') for x in g[k] if isinstance(x, dict)] != [x['id'] for x in w[k]]:
                    fields.add('api_keys.list')
                else:
                    for gk, wk in zip(g[k], w[k]):
                        fields.update(f'api_keys.{f}' for f in wk if not same(gk.get(f), wk[f]))
                        if set(gk) != set(wk):
                            fields.add('api_keys.schema')
            elif not same(g.get(k), w[k]):
                fields.add(k)
        if set(g) != set(w):
            fields.add('schema')
    if fields:
        problems.append(f'mismatch-{"+".join(sorted(fields))}: fields of reported users differ')
    if not problems and [m['id'] for m in out['matches']] != sorted(want):
        problems.append('wrong-order: matches are not sorted by id')
    return '; '.join(problems) if problems else None
