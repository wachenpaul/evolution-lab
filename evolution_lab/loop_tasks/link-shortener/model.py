"""Trusted in-memory model of the shortener specification (independent of the reference implementation)."""
import calendar
import datetime
import json

UNRESERVED = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~'
KEEP = "!$&'()*+,;=:@/?"
RESERVED = ('api', 'admin', 'static', 'health', 'login', 'links', 'robots', 'favicon')
HEX = '0123456789abcdefABCDEF'
JSON_TYPE = 'application/json; charset=utf-8'


# --------------------------------------------------------------------------- URL normalization
def _escape_text(text):
    """Returns the normalized text or None for a broken escape."""
    out = []
    index = 0
    while index < len(text):
        ch = text[index]
        if ch == '%':
            pair = text[index + 1:index + 3]
            if len(pair) < 2 or pair[0] not in HEX or pair[1] not in HEX:
                return None
            char = chr(int(pair, 16))
            out.append(char if char in UNRESERVED else '%' + pair.upper())
            index += 3
            continue
        if ch in UNRESERVED or ch in KEEP:
            out.append(ch)
        else:
            for byte in ch.encode('utf-8'):
                out.append('%' + format(byte, '02X'))
        index += 1
    return ''.join(out)


def _dots(path):
    pieces = path.split('/')
    kept = []
    for position, piece in enumerate(pieces[1:], start=1):
        last = position == len(pieces) - 1
        if piece == '.':
            if last:
                kept.append('')
        elif piece == '..':
            if kept:
                kept.pop()
            if last:
                kept.append('')
        else:
            kept.append(piece)
    return '/' + '/'.join(kept)


def _host_ok(host):
    if host.endswith('.'):
        host = host[:-1]
    if host == '' or len(host) > 253:
        return None
    labels = host.split('.')
    for label in labels:
        if not 1 <= len(label) <= 63 or label[0] == '-' or label[-1] == '-':
            return None
        if any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789-' for c in label):
            return None
    numeric = [all(c in '0123456789' for c in label) for label in labels]
    if all(numeric):
        if len(labels) != 4:
            return None
        for label in labels:
            if (label != '0' and label.startswith('0')) or int(label) > 255:
                return None
        return host
    if numeric[-1]:
        return None
    if '.' not in host and host != 'localhost':
        return None
    return host


def normalize_url(raw):
    """Returns (normalized, None) or (None, reason)."""
    text = raw.strip()
    if len(text) > 2048:
        return None, 'too_long'
    for ch in text:
        if ord(ch) < 0x21 or ord(ch) == 0x7F:
            return None, 'invalid_value'
    lowered = text[:8].lower()
    if lowered.startswith('https://'):
        scheme, rest = 'https', text[8:]
    elif lowered[:7] == 'http://':
        scheme, rest = 'http', text[7:]
    else:
        return None, 'invalid_value'
    if '#' in rest:
        rest = rest[:rest.index('#')]
    end = len(rest)
    for mark in '/?':
        if mark in rest:
            end = min(end, rest.index(mark))
    authority, tail = rest[:end], rest[end:]
    if authority == '' or any(c in authority for c in '@[]'):
        return None, 'invalid_value'
    port = None
    if ':' in authority:
        cut = authority.rindex(':')
        digits, authority = authority[cut + 1:], authority[:cut]
        if not (1 <= len(digits) <= 5) or any(c not in '0123456789' for c in digits):
            return None, 'invalid_value'
        port = int(digits)
        if not 1 <= port <= 65535:
            return None, 'invalid_value'
    if any(ord(c) > 127 for c in authority):
        return None, 'invalid_value'
    host = _host_ok(authority.lower())
    if host is None:
        return None, 'invalid_value'
    if host.endswith('.'):
        host = host[:-1]
    if '?' in tail:
        cut = tail.index('?')
        path, query = tail[:cut], tail[cut + 1:]
    else:
        path, query = tail, ''
    path = _escape_text(path if path else '/')
    query = _escape_text(query)
    if path is None or query is None:
        return None, 'invalid_value'
    path = _dots(path)
    kept = []
    for part in query.split('&'):
        if part == '' or part.split('=')[0].lower().startswith('utm_'):
            continue
        kept.append(part)
    out = scheme + '://' + host
    if port is not None and not (port == (80 if scheme == 'http' else 443)):
        out += ':' + str(port)
    out += path
    if kept:
        out += '?' + '&'.join(kept)
    return out, None


# --------------------------------------------------------------------------- time and classification
def iso_to_epoch(text):
    return calendar.timegm(datetime.datetime.strptime(text, '%Y-%m-%dT%H:%M:%SZ').timetuple())


def epoch_to_iso(epoch):
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def day_of(epoch):
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).date()


def parse_stamp(value):
    """Strict YYYY-MM-DDTHH:MM:SSZ -> epoch or None."""
    if len(value) != 20 or value[10] != 'T' or value[19] != 'Z':
        return None
    for position, char in enumerate(value[:19]):
        if position in (4, 7):
            if char != '-':
                return None
        elif position in (13, 16):
            if char != ':':
                return None
        elif position != 10 and char not in '0123456789':
            return None
    try:
        return iso_to_epoch(value)
    except ValueError:
        return None


def parse_day(value):
    if len(value) != 10 or value[4] != '-' or value[7] != '-':
        return None
    if any(c not in '0123456789' for c in value[:4] + value[5:7] + value[8:]):
        return None
    try:
        return datetime.date(int(value[:4]), int(value[5:7]), int(value[8:]))
    except ValueError:
        return None


def referrer_host(value):
    if value == '':
        return '(direct)'
    low = value.lower()
    for prefix in ('https://', 'http://'):
        if low.startswith(prefix):
            rest = value[len(prefix):]
            for mark in '/?#':
                if mark in rest:
                    rest = rest[:rest.index(mark)]
            if '@' in rest:
                rest = rest[rest.rindex('@') + 1:]
            cut = len(rest)
            while cut > 0 and rest[cut - 1] in '0123456789':
                cut -= 1
            if cut > 0 and rest[cut - 1] == ':':
                rest = rest[:cut - 1]
            return rest.lower() if rest else '(unknown)'
    return '(unknown)'


def ua_class(value):
    low = (value or '').lower()
    for words, name in ((('bot', 'crawler', 'spider', 'slurp', 'curl', 'wget'), 'bot'),
                        (('iphone', 'ipad', 'android', 'mobile'), 'mobile'), (('mozilla',), 'desktop')):
        if any(w in low for w in words):
            return name
    return 'other'


def csv_cell(value):
    if value and value[0] in '=+-@':
        value = "'" + value
    if any(c in value for c in ',"\r\n'):
        value = '"' + value.replace('"', '""') + '"'
    return value


# --------------------------------------------------------------------------- the model
class Resp(dict):
    pass


def reply(status, body=None, headers=None):
    headers = dict(headers or {})
    if isinstance(body, (dict, list)):
        headers['content-type'] = JSON_TYPE
    return {'status': status, 'headers': headers, 'body': body}


def err(status, code, headers=None, fields=None):
    body = {'error': {'code': code}}
    if fields is not None:
        body['error']['fields'] = fields
    return reply(status, body, headers)


ROUTES = [('links',), ('link',), ('stats',), ('csv',), ('admin_api',)]


class Model:
    def __init__(self, admin_token, limit, window):
        self.admin, self.limit, self.window = admin_token, limit, window
        self.links = []          # dicts in creation order
        self.next_id = 1
        self.counters = {}       # token -> (window index, count)
        self.gen_counter = 0

    # lookup helpers
    def find(self, code):
        for link in self.links:
            if link['code'].lower() == code.lower():
                return link
        return None

    def view(self, link, host, now):
        status = 'disabled' if link['disabled'] else (
            'expired' if link['expires'] is not None and now >= link['expires'] else 'active')
        return {'code': link['code'], 'short_url': 'http://%s/%s' % (host, link['code']), 'url': link['url'],
                'permanent': link['permanent'], 'created_at': epoch_to_iso(link['created']),
                'expires_at': None if link['expires'] is None else epoch_to_iso(link['expires']),
                'disabled': link['disabled'], 'status': status, 'clicks': len(link['clicks'])}

    # entry point
    def handle_full(self, method, path, query, headers, body, now, new_code=None):
        host = headers.get('host', 'localhost')
        route, code = self.route(path)
        if route is None:
            return err(404, 'not_found')
        allowed = {'links': 'GET, POST', 'link': 'DELETE, GET, PATCH', 'stats': 'GET', 'csv': 'GET', 'admin_api': 'GET',
                   'admin': 'GET', 'admin.js': 'GET', 'health': 'GET', 'redirect': 'GET, HEAD'}[route]
        if method not in [m.strip() for m in allowed.split(',')]:
            return err(405, 'method_not_allowed', {'allow': allowed})
        if route == 'health':
            return reply(200, {'status': 'ok'})
        if route == 'redirect':
            return self.redirect(method, code, headers, now)
        if route == 'admin':
            return {'status': 200, 'headers': {'content-type': 'text/html; charset=utf-8'}, 'body': '<static>'}
        if route == 'admin.js':
            return {'status': 200, 'headers': {}, 'body': '<static>'}
        auth = headers.get('authorization', '')
        token = None
        if len(auth) > 7 and auth[:7].lower() == 'bearer ':
            candidate = auth[7:]
            if 8 <= len(candidate) <= 64 and all(c.isascii() and (c.isalnum() or c in '_-') for c in candidate):
                token = candidate
        if token is None:
            return err(401, 'unauthorized', {'www-authenticate': 'Bearer'})
        rate = {}
        if token != self.admin:
            index = now // self.window
            seen_index, count = self.counters.get(token, (index, 0))
            if seen_index != index:
                count = 0
            reset = (index + 1) * self.window
            rate = {'x-ratelimit-limit': str(self.limit), 'x-ratelimit-reset': str(reset)}
            if count >= self.limit:
                rate.update({'x-ratelimit-remaining': '0', 'retry-after': str(reset - now)})
                self.counters[token] = (index, count)
                return err(429, 'rate_limited', rate)
            self.counters[token] = (index, count + 1)
            rate['x-ratelimit-remaining'] = str(self.limit - count - 1)
        result = self.api(route, method, code, query, token, host, body, now, new_code)
        result['headers'] = {**rate, **result['headers']}
        return result

    def handle(self, method, *args, **kwargs):
        result = self.handle_full(method, *args, **kwargs)
        if method == 'HEAD':
            result['body'] = None
            result['headers'].pop('content-type', None)
        return result

    def route(self, path):
        parts = path.split('/')
        if path == '/api/links':
            return 'links', None
        if path == '/api/admin/links':
            return 'admin_api', None
        if len(parts) == 4 and parts[1] == 'api' and parts[2] == 'links' and self.code_ok(parts[3]):
            return 'link', parts[3]
        if len(parts) == 5 and parts[1] == 'api' and parts[2] == 'links' and self.code_ok(parts[3]):
            if parts[4] == 'stats':
                return 'stats', parts[3]
            if parts[4] == 'clicks.csv':
                return 'csv', parts[3]
        if path in ('/admin', '/admin.js', '/health'):
            return path[1:], None
        if len(parts) == 2 and self.code_ok(parts[1]):
            return 'redirect', parts[1]
        return None, None

    @staticmethod
    def code_ok(text):
        return 3 <= len(text) <= 32 and all(c.isascii() and (c.isalnum() or c in '_-') for c in text)

    # body helpers
    @staticmethod
    def parse_object(body):
        try:
            value = json.loads(body.decode('utf-8')) if body else None
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def check_stamp(self, value, now):
        if not isinstance(value, str):
            return 'wrong_type'
        parsed = parse_stamp(value)
        return 'invalid_value' if parsed is None or parsed <= now else None

    def fields_error(self, problems):
        return err(422, 'validation_failed', fields=problems)

    # API
    def api(self, route, method, code, query, token, host, body, now, new_code):
        if route == 'links':
            return self.create(token, host, body, now, new_code) if method == 'POST' else self.listing(token, host, query, now)
        if route == 'admin_api':
            return self.admin_list(token, host, query, now)
        link = self.find(code)
        if link is None or (token != self.admin and link['owner'] != token):
            return err(404, 'not_found')
        if route == 'link':
            if method == 'GET':
                return reply(200, self.view(link, host, now))
            if method == 'DELETE':
                self.links.remove(link)
                return reply(204)
            return self.patch(link, host, body, now)
        if route == 'stats':
            return self.stats(link, query, now)
        out = ['timestamp,referrer_host,referrer,ua_class']
        for click in link['clicks']:
            out.append(','.join(csv_cell(v) for v in (epoch_to_iso(click['at']), click['host'], click['referrer'], click['ua'])))
        return {'status': 200, 'body': ''.join(line + '\r\n' for line in out),
                'headers': {'content-type': 'text/csv; charset=utf-8',
                            'content-disposition': 'attachment; filename="clicks-%s.csv"' % link['code']}}

    def create(self, token, host, body, now, new_code):
        data = self.parse_object(body)
        if data is None:
            return err(400, 'invalid_json')
        problems = []
        normalized = None
        if data.get('url') is None:
            problems.append({'field': 'url', 'code': 'required'})
        elif not isinstance(data['url'], str):
            problems.append({'field': 'url', 'code': 'wrong_type'})
        else:
            normalized, reason = normalize_url(data['url'])
            if reason:
                problems.append({'field': 'url', 'code': reason})
        alias = data.get('alias')
        if alias is not None:
            if not isinstance(alias, str):
                problems.append({'field': 'alias', 'code': 'wrong_type'})
            elif len(alias) < 3:
                problems.append({'field': 'alias', 'code': 'too_short'})
            elif len(alias) > 32:
                problems.append({'field': 'alias', 'code': 'too_long'})
            elif not (alias[0].isascii() and alias[0].isalnum()) or any(
                    not (c.isascii() and (c.isalnum() or c in '_-')) for c in alias):
                problems.append({'field': 'alias', 'code': 'invalid_value'})
            elif alias.lower() in RESERVED:
                problems.append({'field': 'alias', 'code': 'reserved'})
        expires = data.get('expires_at')
        if expires is not None:
            reason = self.check_stamp(expires, now)
            if reason:
                problems.append({'field': 'expires_at', 'code': reason})
        if 'permanent' in data and not isinstance(data['permanent'], bool):
            problems.append({'field': 'permanent', 'code': 'wrong_type'})
        for name in sorted(set(data) - {'url', 'alias', 'expires_at', 'permanent'}):
            problems.append({'field': name, 'code': 'unknown_field'})
        if problems:
            return self.fields_error(problems)
        if alias is not None:
            if self.find(alias):
                return err(409, 'alias_taken')
            chosen = alias
        else:
            chosen = new_code
        link = {'id': self.next_id, 'code': chosen, 'url': normalized, 'permanent': data.get('permanent', False),
                'owner': token, 'created': now, 'expires': None if expires is None else parse_stamp(expires),
                'disabled': False, 'clicks': []}
        self.next_id += 1
        self.links.append(link)
        return reply(201, self.view(link, host, now), {'location': '/api/links/' + chosen})

    def listing(self, token, host, query, now):
        cursor = query.get('cursor')
        after = 0
        if cursor is not None:
            digits = cursor[1:]
            if cursor[:1] != 'c' or digits == '' or any(c not in '0123456789' for c in digits) or (
                    len(digits) > 1 and digits[0] == '0') or not cursor.isascii():
                return err(400, 'invalid_cursor')
            after = int(digits)
        limit = 20
        if 'limit' in query:
            text = query['limit']
            body = text[1:] if text.startswith('-') else text
            if body == '' or any(c not in '0123456789' for c in body) or (len(body) > 1 and body[0] == '0'):
                return self.fields_error([{'field': 'limit', 'code': 'wrong_type'}])
            limit = int(text)
            if not 1 <= limit <= 100:
                return self.fields_error([{'field': 'limit', 'code': 'out_of_range'}])
        mine = [l for l in self.links if l['owner'] == token and l['id'] > after]
        page = mine[:limit]
        return reply(200, {'items': [self.view(l, host, now) for l in page],
                           'next_cursor': 'c%d' % page[-1]['id'] if len(mine) > limit else None})

    def patch(self, link, host, body, now):
        data = self.parse_object(body)
        if data is None:
            return err(400, 'invalid_json')
        problems = []
        for name in ('disabled', 'permanent'):
            if name in data and not isinstance(data[name], bool):
                problems.append({'field': name, 'code': 'wrong_type'})
        if data.get('expires_at') is not None:
            reason = self.check_stamp(data['expires_at'], now)
            if reason:
                problems.append({'field': 'expires_at', 'code': reason})
        # report in the order of the PATCH field list: disabled, expires_at, permanent
        order = {'disabled': 0, 'expires_at': 1, 'permanent': 2}
        problems.sort(key=lambda p: order[p['field']])
        for name in sorted(set(data) - set(order)):
            problems.append({'field': name, 'code': 'unknown_field'})
        if problems:
            return self.fields_error(problems)
        if 'disabled' in data:
            link['disabled'] = data['disabled']
        if 'permanent' in data:
            link['permanent'] = data['permanent']
        if 'expires_at' in data:
            link['expires'] = None if data['expires_at'] is None else parse_stamp(data['expires_at'])
        return reply(200, self.view(link, host, now))

    def stats(self, link, query, now):
        problems = []
        low = parse_day(query['from']) if 'from' in query else day_of(link['created'])
        high = parse_day(query['to']) if 'to' in query else day_of(now)
        if low is None:
            problems.append({'field': 'from', 'code': 'invalid_value'})
        if high is None:
            problems.append({'field': 'to', 'code': 'invalid_value'})
        elif low is not None:
            if high < low:
                problems.append({'field': 'to', 'code': 'invalid_value'})
            elif (high - low).days >= 366:
                problems.append({'field': 'to', 'code': 'out_of_range'})
        if problems:
            return self.fields_error(problems)
        days = {}
        hosts = {}
        agents = {'bot': 0, 'mobile': 0, 'desktop': 0, 'other': 0}
        total = 0
        for click in link['clicks']:
            day = day_of(click['at'])
            if low <= day <= high:
                total += 1
                days[day] = days.get(day, 0) + 1
                hosts[click['host']] = hosts.get(click['host'], 0) + 1
                agents[click['ua']] += 1
        by_day = []
        for offset in range((high - low).days + 1):
            day = low + datetime.timedelta(days=offset)
            by_day.append({'date': day.isoformat(), 'clicks': days.get(day, 0)})
        ordered = sorted(hosts.items(), key=lambda item: (-item[1], item[0]))
        return reply(200, {'code': link['code'], 'from': low.isoformat(), 'to': high.isoformat(), 'total': total,
                           'by_day': by_day, 'by_referrer': [{'host': h, 'clicks': c} for h, c in ordered],
                           'by_ua': agents})

    def admin_list(self, token, host, query, now):
        if token != self.admin:
            return err(403, 'forbidden')
        sort, order = query.get('sort', 'created_at'), query.get('order', 'desc')
        problems = []
        if sort not in ('created_at', 'code', 'url', 'clicks', 'status'):
            problems.append({'field': 'sort', 'code': 'invalid_value'})
        if order not in ('asc', 'desc'):
            problems.append({'field': 'order', 'code': 'invalid_value'})
        if problems:
            return self.fields_error(problems)
        return reply(200, {'items': self.admin_items(host, now, sort, order), 'total': len(self.links)})

    def admin_items(self, host, now, sort, order):
        views = [(l['id'], self.view(l, host, now)) for l in self.links]

        def key(pair):
            item = pair[1]
            if sort == 'code':
                return item['code'].lower()
            return item['created_at'] if sort == 'created_at' else item[sort]

        views.sort(key=lambda pair: pair[0])
        if order == 'desc':
            views.sort(key=key, reverse=True)
        else:
            views.sort(key=key)
        return [v for _, v in views]

    def redirect(self, method, code, headers, now):
        link = self.find(code)
        if link is None or link['disabled']:
            return err(404, 'not_found')
        if link['expires'] is not None and now >= link['expires']:
            return err(410, 'link_expired')
        if method == 'GET':
            referrer = headers.get('referer', '')
            link['clicks'].append({'at': now, 'referrer': referrer, 'host': referrer_host(referrer),
                                   'ua': ua_class(headers.get('user-agent'))})
        return reply(301 if link['permanent'] else 302, None,
                     {'location': link['url'],
                      'cache-control': 'public, max-age=86400' if link['permanent'] else 'no-store'})
