"""Storage and logic of the URL shortener."""
import calendar
import csv
import datetime
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse

from .urlnorm import normalize

ALPHABET = '23456789abcdefghjkmnpqrstuvwxyz'
RESERVED = {'api', 'admin', 'static', 'health', 'login', 'links', 'robots', 'favicon'}
TOKEN = re.compile(r'[A-Za-z0-9_-]{8,64}')
ALIAS = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]*')
TIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z')
DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')


class ApiError(Exception):
    def __init__(self, status, code, headers=None, **extra):
        super().__init__(code)
        self.status, self.code, self.headers, self.extra = status, code, headers or {}, extra

    def payload(self):
        return {'error': {'code': self.code, 'message': self.code.replace('_', ' '), **self.extra}}


def iso(epoch):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(epoch))


def parse_time(text):
    try:
        if not TIME.fullmatch(text):
            return None
        return calendar.timegm(datetime.datetime.strptime(text, '%Y-%m-%dT%H:%M:%SZ').timetuple())
    except ValueError:
        return None


def parse_date(text):
    try:
        return datetime.date.fromisoformat(text) if DATE.fullmatch(text) else None
    except ValueError:
        return None


def utc_date(epoch):
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).date()


def ua_class(agent):
    low = (agent or '').lower()
    if any(w in low for w in ('bot', 'crawler', 'spider', 'slurp', 'curl', 'wget')):
        return 'bot'
    if any(w in low for w in ('iphone', 'ipad', 'android', 'mobile')):
        return 'mobile'
    return 'desktop' if 'mozilla' in low else 'other'


def referrer_host(header):
    if not header:
        return '(direct)'
    match = re.match(r'(?i)https?://([^/?#]*)', header)
    if not match:
        return '(unknown)'
    host = re.sub(r':[0-9]*$', '', match.group(1).rpartition('@')[2])
    return host.lower() if host else '(unknown)'


def csv_field(value):
    if value[:1] in ('=', '+', '-', '@'):
        value = "'" + value
    if any(c in value for c in ',"\r\n'):
        value = '"' + value.replace('"', '""') + '"'
    return value


class Store:
    def __init__(self, data_dir, admin_token, limit, window):
        os.makedirs(data_dir, exist_ok=True)
        self.db = sqlite3.connect(os.path.join(data_dir, 'shortener.sqlite3'), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS links (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL, folded TEXT UNIQUE NOT NULL,
              url TEXT NOT NULL, permanent INTEGER NOT NULL, owner TEXT NOT NULL, created_at TEXT NOT NULL,
              expires_at TEXT, disabled INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS clicks (id INTEGER PRIMARY KEY AUTOINCREMENT, link_id INTEGER NOT NULL, at INTEGER NOT NULL,
              referrer TEXT NOT NULL, host TEXT NOT NULL, ua TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS windows (token TEXT NOT NULL, window INTEGER NOT NULL, count INTEGER NOT NULL,
              PRIMARY KEY (token, window));
        """)
        self.lock = threading.RLock()
        self.admin_token, self.limit, self.window = admin_token, limit, window
        self.now = 0

    # ---------------------------------------------------------------- helpers
    def fail(self, status, code, headers=None, **extra):
        raise ApiError(status, code, headers, **extra)

    def body(self, raw):
        try:
            value = json.loads(raw.decode('utf-8')) if raw else None
        except (ValueError, UnicodeDecodeError):
            value = None
        if not isinstance(value, dict):
            self.fail(400, 'invalid_json')
        return value

    def validate(self, body, spec):
        problems = []
        for name, required, nullable, checker in spec:
            if name not in body or (body[name] is None and required):
                if required:
                    problems.append({'field': name, 'code': 'required'})
            elif body[name] is None:
                if not nullable:
                    problems.append({'field': name, 'code': 'wrong_type'})
            else:
                code = checker(body[name])
                if code:
                    problems.append({'field': name, 'code': code})
        known = {s[0] for s in spec}
        problems.extend({'field': n, 'code': 'unknown_field'} for n in sorted(set(body) - known))
        if problems:
            self.fail(422, 'validation_failed', fields=problems)

    def status_of(self, row):
        if row['disabled']:
            return 'disabled'
        if row['expires_at'] and self.now >= parse_time(row['expires_at']):
            return 'expired'
        return 'active'

    def view(self, row, host, admin=False):
        count = self.db.execute('SELECT COUNT(*) FROM clicks WHERE link_id = ?', (row['id'],)).fetchone()[0]
        view = {'code': row['code'], 'short_url': 'http://%s/%s' % (host, row['code']), 'url': row['url'],
                'permanent': bool(row['permanent']), 'created_at': row['created_at'], 'expires_at': row['expires_at'],
                'disabled': bool(row['disabled']), 'status': self.status_of(row), 'clicks': count}
        return view

    def by_code(self, code):
        return self.db.execute('SELECT * FROM links WHERE folded = ?', (code.casefold(),)).fetchone()

    # ---------------------------------------------------------------- auth and rate limit
    def authenticate(self, headers):
        header = headers.get('authorization', '')
        match = re.fullmatch(r'(?i:bearer) ([^ ]+)', header)
        if not match or not TOKEN.fullmatch(match.group(1)):
            self.fail(401, 'unauthorized', {'WWW-Authenticate': 'Bearer'})
        return match.group(1)

    def rate_limit(self, token):
        """Returns the rate-limit headers; raises 429 when the window is used up."""
        if token == self.admin_token:
            return {}
        window = self.now // self.window
        reset = (window + 1) * self.window
        row = self.db.execute('SELECT count FROM windows WHERE token = ? AND window = ?', (token, window)).fetchone()
        count = row['count'] if row else 0
        headers = {'X-RateLimit-Limit': str(self.limit), 'X-RateLimit-Reset': str(reset)}
        if count >= self.limit:
            headers.update({'X-RateLimit-Remaining': '0', 'Retry-After': str(reset - self.now)})
            raise ApiError(429, 'rate_limited', headers)
        self.db.execute('INSERT OR REPLACE INTO windows VALUES (?,?,?)', (token, window, count + 1))
        self.db.execute('DELETE FROM windows WHERE token = ? AND window < ?', (token, window))
        headers['X-RateLimit-Remaining'] = str(self.limit - count - 1)
        return headers

    def owned(self, token, code):
        row = self.by_code(code)
        if row is None or (token != self.admin_token and row['owner'] != token):
            self.fail(404, 'not_found')
        return row

    # ---------------------------------------------------------------- links
    def create(self, token, raw, host):
        body = self.body(raw)

        def url_check(value):
            if not isinstance(value, str):
                return 'wrong_type'
            return normalize(value)[1]

        def alias_check(value):
            if not isinstance(value, str):
                return 'wrong_type'
            if len(value) < 3:
                return 'too_short'
            if len(value) > 32:
                return 'too_long'
            if not ALIAS.fullmatch(value):
                return 'invalid_value'
            return 'reserved' if value.casefold() in RESERVED else None

        def expiry_check(value):
            if not isinstance(value, str):
                return 'wrong_type'
            parsed = parse_time(value)
            return 'invalid_value' if parsed is None or parsed <= self.now else None

        self.validate(body, [('url', True, False, url_check), ('alias', False, True, alias_check),
                             ('expires_at', False, True, expiry_check),
                             ('permanent', False, False, lambda v: None if isinstance(v, bool) else 'wrong_type')])
        alias = body.get('alias')
        if alias is not None:
            if self.by_code(alias):
                self.fail(409, 'alias_taken')
            code = alias
        else:
            while True:
                code = ''.join(secrets.choice(ALPHABET) for _ in range(7))
                if not self.by_code(code) and code not in RESERVED:
                    break
        cursor = self.db.execute('INSERT INTO links (code, folded, url, permanent, owner, created_at, expires_at) '
                                 'VALUES (?,?,?,?,?,?,?)', (code, code.casefold(), normalize(body['url'])[0],
                                                           int(body.get('permanent', False)), token, iso(self.now),
                                                           body.get('expires_at')))
        row = self.db.execute('SELECT * FROM links WHERE id = ?', (cursor.lastrowid,)).fetchone()
        return 201, {'Location': '/api/links/' + code}, self.view(row, host)

    def paginate(self, rows, query, host, admin=False):
        cursor, limit = query.get('cursor'), 20
        if cursor is not None and not re.fullmatch(r'c(0|[1-9][0-9]*)', cursor):
            self.fail(400, 'invalid_cursor')
        problems = []
        if 'limit' in query:
            if not re.fullmatch(r'-?(0|[1-9][0-9]*)', query['limit']):
                problems.append({'field': 'limit', 'code': 'wrong_type'})
            elif not 1 <= int(query['limit']) <= 100:
                problems.append({'field': 'limit', 'code': 'out_of_range'})
            else:
                limit = int(query['limit'])
        if problems:
            self.fail(422, 'validation_failed', fields=problems)
        rows = [r for r in rows if cursor is None or r['id'] > int(cursor[1:])]
        chunk = rows[:limit]
        return 200, {}, {'items': [self.view(r, host, admin) for r in chunk],
                         'next_cursor': 'c%d' % chunk[-1]['id'] if len(rows) > limit else None}

    def list(self, token, query, host):
        rows = self.db.execute('SELECT * FROM links WHERE owner = ? ORDER BY id', (token,)).fetchall()
        return self.paginate(rows, query, host)

    def get(self, token, code, host):
        return 200, {}, self.view(self.owned(token, code), host)

    def patch(self, token, code, raw, host):
        row = self.owned(token, code)
        body = self.body(raw)

        def expiry_check(value):
            if not isinstance(value, str):
                return 'wrong_type'
            parsed = parse_time(value)
            return 'invalid_value' if parsed is None or parsed <= self.now else None

        flag = lambda v: None if isinstance(v, bool) else 'wrong_type'  # noqa: E731
        self.validate(body, [('disabled', False, False, flag), ('expires_at', False, True, expiry_check),
                             ('permanent', False, False, flag)])
        updates = {'disabled': int(body['disabled']) if 'disabled' in body else row['disabled'],
                   'permanent': int(body['permanent']) if 'permanent' in body else row['permanent'],
                   'expires_at': body['expires_at'] if 'expires_at' in body else row['expires_at']}
        self.db.execute('UPDATE links SET disabled = ?, permanent = ?, expires_at = ? WHERE id = ?',
                        (updates['disabled'], updates['permanent'], updates['expires_at'], row['id']))
        return 200, {}, self.view(self.db.execute('SELECT * FROM links WHERE id = ?', (row['id'],)).fetchone(), host)

    def delete(self, token, code):
        row = self.owned(token, code)
        self.db.execute('DELETE FROM clicks WHERE link_id = ?', (row['id'],))
        self.db.execute('DELETE FROM links WHERE id = ?', (row['id'],))
        return 204, {}, None

    # ---------------------------------------------------------------- analytics
    def stats(self, token, code, query):
        row = self.owned(token, code)
        problems = []
        low = parse_date(query['from']) if 'from' in query else utc_date(parse_time(row['created_at']))
        high = parse_date(query['to']) if 'to' in query else utc_date(self.now)
        if low is None:
            problems.append({'field': 'from', 'code': 'invalid_value'})
        if high is None:
            problems.append({'field': 'to', 'code': 'invalid_value'})
        elif low is not None:
            if high < low:
                problems.append({'field': 'to', 'code': 'invalid_value'})
            elif (high - low).days + 1 > 366:
                problems.append({'field': 'to', 'code': 'out_of_range'})
        if problems:
            self.fail(422, 'validation_failed', fields=problems)
        counts, hosts, agents = {}, {}, {'bot': 0, 'mobile': 0, 'desktop': 0, 'other': 0}
        total = 0
        for click in self.db.execute('SELECT * FROM clicks WHERE link_id = ? ORDER BY id', (row['id'],)).fetchall():
            day = utc_date(click['at'])
            if low <= day <= high:
                total += 1
                counts[day] = counts.get(day, 0) + 1
                hosts[click['host']] = hosts.get(click['host'], 0) + 1
                agents[click['ua']] += 1
        days = []
        for offset in range((high - low).days + 1):
            day = low + datetime.timedelta(days=offset)
            if day in counts:
                days.append({'date': day.isoformat(), 'clicks': counts.get(day, 0)})
        referrers = [{'host': h, 'clicks': c} for h, c in sorted(hosts.items(), key=lambda x: (-x[1], x[0]))]
        return 200, {}, {'code': row['code'], 'from': low.isoformat(), 'to': high.isoformat(), 'total': total,
                         'by_day': days, 'by_referrer': referrers, 'by_ua': agents}

    def export(self, token, code):
        row = self.owned(token, code)
        out = io.StringIO()
        out.write('timestamp,referrer_host,referrer,ua_class\r\n')
        for click in self.db.execute('SELECT * FROM clicks WHERE link_id = ? ORDER BY id', (row['id'],)).fetchall():
            out.write(','.join(csv_field(v) for v in (iso(click['at']), click['host'], click['referrer'], click['ua'])) + '\r\n')
        return 200, {'Content-Type': 'text/csv; charset=utf-8',
                     'Content-Disposition': 'attachment; filename="clicks-%s.csv"' % row['code']}, out.getvalue().encode()

    # ---------------------------------------------------------------- admin
    def admin_list(self, token, query, host):
        if token != self.admin_token:
            self.fail(403, 'forbidden')
        sort, order = query.get('sort', 'created_at'), query.get('order', 'desc')
        problems = []
        if sort not in ('created_at', 'code', 'url', 'clicks', 'status'):
            problems.append({'field': 'sort', 'code': 'invalid_value'})
        if order not in ('asc', 'desc'):
            problems.append({'field': 'order', 'code': 'invalid_value'})
        if problems:
            self.fail(422, 'validation_failed', fields=problems)
        items = [self.view(r, host, True) for r in self.db.execute('SELECT * FROM links ORDER BY id').fetchall()]
        ids = {self.by_code(i['code'])['id']: i for i in items}
        keyed = [(i['code'].casefold() if sort == 'code' else i[sort], row_id, i) for row_id, i in ids.items()]
        keyed.sort(key=lambda t: t[1])
        keyed.sort(key=lambda t: t[0], reverse=order == 'desc')  # stable: ties stay in ascending id order
        return 200, {}, {'items': [t[2] for t in keyed], 'total': len(keyed)}

    # ---------------------------------------------------------------- redirect
    def redirect(self, code, headers, method):
        row = self.by_code(code)
        if row is None or row['disabled']:
            self.fail(404, 'not_found')
        if row['expires_at'] and self.now >= parse_time(row['expires_at']):
            self.fail(410, 'link_expired')
        if method == 'GET':
            referrer = headers.get('referer', '')
            self.db.execute('INSERT INTO clicks (link_id, at, referrer, host, ua) VALUES (?,?,?,?,?)',
                            (row['id'], self.now, referrer, referrer_host(referrer), ua_class(headers.get('user-agent'))))
        cache = 'public, max-age=86400' if row['permanent'] else 'no-store'
        return (301 if row['permanent'] else 302), {'Location': row['url'], 'Cache-Control': cache}, None
