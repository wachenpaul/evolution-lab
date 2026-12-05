"""All hidden scenarios of link-shortener. Each builder returns a Scenario (steps plus model-computed answers)."""
import random

from shortener_harness import Scenario, gen, WORDS, UA_DESKTOP, UA_MOBILE, NO_BODY
import shortener_model as model

CASES = []


def case(function):
    CASES.append((function.__name__.replace('_', '-'), function))
    return function


def token(rng, prefix='tok'):
    return prefix + '_' + ''.join(rng.choice('abcdefghijklmnopqrstuvwxyz0123456789') for _ in range(rng.randint(8, 14)))


def align(sc, offset, window=None):
    window = window or sc.config['window']
    sc.t = (sc.t // window) * window + offset


# --------------------------------------------------------------------------------------------- URL normalization
URL_TABLE = [
    'http://example.com', 'https://example.com', 'HTTP://EXAMPLE.COM/Path', 'http://example.com:80', 'http://example.com:443',
    'https://example.com:443/', 'https://example.com:80', 'http://example.com:8080/x', 'http://example.com:08080',
    'http://example.com:0', 'http://example.com:65535', 'http://example.com:65536', 'http://example.com:',
    'http://example.com:abc', 'http://example.com:1234567', 'http://example.com./x', 'http://example.com../x',
    'http://.example.com', 'http://exa..mple.com', 'http://-a.com', 'http://a-.com', 'http://a-b.com', 'http://a_b.com',
    'http://1.2.3.4', 'http://01.2.3.4', 'http://1.2.3', 'http://1.2.3.4.5', 'http://256.1.1.1', 'http://1.2.3.4:81/',
    'http://a.1', 'http://a.b.c.1', 'http://0.0.0.0', 'http://localhost', 'http://localhost:3000/x', 'http://LOCALHOST./',
    'http://intranet', 'http://[::1]/', 'http://user@example.com', 'http://user:pw@example.com', 'http://example.com/@x',
    'http://m\u00fcnchen.de/', 'http://example\u212a.com/', 'http://' + 'a' * 63 + '.com', 'http://' + 'a' * 64 + '.com',
    'http://' + '.'.join(['a' * 63, 'b' * 63, 'c' * 63, 'd' * 61]) + '/', 'http://' + '.'.join(['a' * 63, 'b' * 63, 'c' * 63, 'd' * 62]) + '/',
    'http://a.b/a/b/../c', 'http://a.b/a/./b', 'http://a.b/../a', 'http://a.b/a/..', 'http://a.b/a/.', 'http://a.b/a//b',
    'http://a.b/%7Euser', 'http://a.b/%7euser', 'http://a.b/%41%42', 'http://a.b/%2f', 'http://a.b/%2F%2f', 'http://a.b/%zz',
    'http://a.b/%4', 'http://a.b/%', 'http://a.b/a%20b', 'http://a.b/a b', 'http://a.b/\u00e9', 'http://a.b/\u20ac/x',
    'http://a.b/\u00e9?q=\u00e9', "http://a.b/'()*!$,;=:@", 'http://a.b/"<>', 'http://a.b/a\\b', 'http://a.b/{x}', 'http://a.b/a|b',
    'http://a.b/a^b', 'http://a.b/a`b', 'http://a.b/[x]', 'http://a.b/%2e', 'http://a.b/%2e%2e/a', 'http://a.b/a/%2e%2E/b',
    'http://a.b/.%2e/x', 'http://a.b/a/./', 'http://a.b/./', 'http://a.b/..%2f', 'http://a.b/a/b/c/../../..', 'http://a.b/a/b/c/../../../..',
    'http://a.b?', 'http://a.b?a', 'http://a.b?a=', 'http://a.b?=b', 'http://a.b?&&', 'http://a.b?a=1&&b=2',
    'http://a.b?utm_source=x', 'http://a.b?UTM_SOURCE=x&a=1', 'http://a.b?a=1&utm_medium', 'http://a.b?utm', 'http://a.b?utmx=1',
    'http://a.b?x_utm_a=1', 'http://a.b?a=utm_b', 'http://a.b?%55tm_a=1&b=2', 'http://a.b?u%74m_a', 'http://a.b?a=1?b=2',
    'http://a.b?q=a b', 'http://a.b?q=a%20b', 'http://a.b?q=%e2%82%ac', 'http://a.b?q=\u20ac', 'http://a.b?q=[1,2]',
    'http://a.b?q={"a":1}', 'http://a.b?a=%7E&b=%7e', 'http://a.b?a=1&A=2', 'http://a.b?utm_a=1&utm_b=2', 'http://a.b/?',
    'http://a.b/x?#f', 'http://a.b#', 'http://a.b/#frag', 'http://a.b?q=1#a?b', 'http://a.b/p?x=%', 'http://a.b/p?x=%1',
    'http://a.b/p?x=%G1', 'http://a.b/%25', 'http://a.b/%2525', 'http://a.b/100%', 'http://a.b/a;b=c', 'http://a.b/~x/_y/-z/.w',
    ' http://a.b/ ', '\thttp://a.b/\n', 'http://a.b/ ', '\u3000http://a.b/\u3000', 'http://a.b/x\u00a0y', 'http://a.b/x\ty',
    'http://a.b/x\x7fy', 'http://a.b/\x00', 'ftp://a.b/', 'http:/a.b', 'http//a.b', 'a.b', '//a.b', 'httpss://a.b', 'http://',
    'https:///x', 'hTTps://A.B/', '', '   ', 'javascript:alert(1)', 'mailto:a@b.c', 'http://a.b/' + 'x' * 2037, 'http://a.b/' + 'x' * 2038,
    'http://a.b/' + '\u00e9' * 2037, ' ' * 5 + 'http://a.b/' + 'x' * 2037 + ' ' * 9, 'http://a.b/?utm_a=1#' + 'f' * 3000,
    'http://example.com//', 'http://example.com///a///', 'http://a.b/a/../../b', 'http://a.b/a/b/..', 'http://a.b/a/b/../',
    'http://a.b/a/b/./.', 'http://a.b/a?x=1/../b', 'http://a.b/%C3%A9', 'http://a.b/%c3%a9', 'http://a.b/%E2%82%ac?%E2%82%ac',
    'http://a.b:80/x:80', 'http://a:b@c.d/', 'http://a.b/:80', 'http://a.b:/', 'http://:80/', 'http://.:80/', 'http://a.b.:80/',
    'HTTPS://WWW.GOOGLE.COM:443/Search?Q=Rust&utm_campaign=Z#top', 'http://A.B/%7Efoo/%7efoo/%2Efoo', 'http://a.b/x%2',
]


@case
def url_normalization_table(rng, name):
    sc = Scenario(rng, name)
    for index, url in enumerate(URL_TABLE):
        sc.post(sc.admin, {'url': url, 'alias': 'n%03d' % index})
    for index, value in enumerate([5, None, ['http://a.b/'], {'u': 1}, True, 1.5]):
        sc.post(sc.admin, {'url': value, 'alias': 'w%03d' % index})
    return sc


PIECES = ['http://', 'https://', 'HTTP://', 'ftp://', '//', 'a', 'b', 'com', '.', '..', '/', '/', '?', '&', '=', '#', '%', '%7e', '%2F',
          '%2e', '%zz', '%4', 'x', 'example', 'Example', '.com', '-', '_', ':', '80', '443', '0080', '65536', '0', '1.2.3.4',
          '256', '@', '[', ']', ' ', '\t', '\u00e9', '\u20ac', '\u212a', '{', '}', '|', '"', 'utm_a', 'UTM_b', 'utm_', '%75tm_x',
          'localhost', '.org', "'", '+', ',', '~', '\u00a0', '\x7f', '999', '1', 'a.b', '%E2%82%AC', '%c3%a9', ';', '!', '*']


def random_url(rng):
    host = rng.choice(['example.com', 'A.b.C', '1.2.3.4', 'localhost', 'EXAMPLE.org.', 'sub.example.co.uk', 'x-y.z', 'a.b', '10.0.0.255'])
    text = rng.choice(['http://', 'https://', 'HTTP://', 'Https://']) + host
    if rng.random() < 0.3:
        text += ':' + rng.choice(['80', '443', '8080', '0080', '65535', '1', '00443', '99999', '0'])
    for _ in range(rng.randint(0, 3)):
        text += '/' + rng.choice(['a', 'b', '.', '..', '%7e', '%2e', '%2E%2e', '%41', 'x%20y', '\u00e9', '', 'c;d', "q'r", '[z]', '%2F', '~'])
    if rng.random() < 0.7:
        text += '?' + '&'.join(rng.choice(['a=1', 'b', 'utm_x=1', 'UTM_Y', '%75tm_z=2', 'k=%7e', 'q=\u20ac', 'c=d e'.replace(' ', '%20'), '', 'e=[1]', 'f=%41%61', 'x=%2f', 'u=utm_a'])
                                for _ in range(rng.randint(0, 4)))
    if rng.random() < 0.3:
        text += '#' + rng.choice(['f', 'a?b', '', '%'])
    if rng.random() < 0.35:
        # mutate: insert random piece at random position
        position = rng.randint(0, len(text))
        text = text[:position] + rng.choice(PIECES) + text[position:]
    if rng.random() < 0.1:
        text = ' ' * rng.randint(1, 3) + text + rng.choice(['', ' ', '\n'])
    return text


def url_fuzz(rng, name):
    sc = Scenario(rng, name)
    for index in range(90):
        sc.post(sc.admin, {'url': random_url(rng) if rng.random() < 0.85 else ''.join(rng.choice(PIECES) for _ in range(rng.randint(1, 12))),
                           'alias': 'f%03d' % index})
    return sc


for letter in 'abc':
    CASES.append(('url-normalization-fuzz-' + letter, url_fuzz))


@case
def url_length_and_redirect_location(rng, name):
    """Stored (normalized) url is exactly what redirects send."""
    sc = Scenario(rng, name)
    a = token(rng)
    for index, url in enumerate(['HTTP://Example.COM:80/a/./b/../c?utm_source=x&a=1&&B=%7e#frag', 'https://EXAMPLE.org./%e2%82%AC/%2e%2E/x',
                                 'http://example.com:0080/p%2fq?%75tm_a=1', 'http://1.2.3.4:8080/p/q/?a=%41&b=[x]', 'http://localhost.:80',
                                 'http://a.b/\u00e9/\u20ac?q=\u00fc']):
        sc.post(a, {'url': url, 'alias': 'loc%d' % index})
        sc.hit('loc%d' % index)
        sc.get(a, '/api/links/loc%d' % index)
    return sc


# --------------------------------------------------------------------------------------------- validation of fields
@case
def create_validation_rules(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    ok = 'http://example.com/'
    for alias in ['ab', 'abc', 'a' * 32, 'a' * 33, '-abc', '_abc', 'a-b_c', 'a b', 'a.b', 'caf\u00e9', 'abc!', 'ABC', '9ab', '', ' abc', 'abc ',
                  'api', 'API', 'Admin', 'static', 'HEALTH', 'login', 'Links', 'robots', 'favicon', 'apis', 'a/b', '\u0661\u0662\u0663', 'x' * 32,
                  '\u00df' * 3]:
        sc.post(a, {'url': ok, 'alias': alias})
    for value in [5, True, ['abc'], {'a': 1}, 1.5, None]:
        sc.post(a, {'url': ok, 'alias': value})
    for expires in ['2040-01-01T00:00:00Z', '2040-02-30T00:00:00Z', '2040-02-29T00:00:00Z', '2039-02-29T00:00:00Z', '2040-01-01T00:00:00z',
                    '2040-01-01T00:00:00', '2040-01-01 00:00:00Z', '2040-01-01T00:00Z', '2040-01-01T24:00:00Z', '2040-01-01T23:59:60Z',
                    '2040-13-01T00:00:00Z', '2040-1-1T00:00:00Z', '2040-01-01T00:00:00+00:00', '2040-01-01T00:00:00.000Z', ' 2040-01-01T00:00:00Z',
                    '', 'tomorrow', 20400101, True, None, '0001-01-01T00:00:00Z', '9999-12-31T23:59:59Z', '2040-01-01t00:00:00Z']:
        sc.post(a, {'url': ok, 'expires_at': expires})
    for delta in (-1, 0, 1, 2):
        sc.post(a, {'url': ok, 'expires_at': model.epoch_to_iso(sc.t + delta + 1)}, dt=0)
    for value in ['yes', 1, 0, None, 'true', [], {}]:
        sc.post(a, {'url': ok, 'permanent': value})
    sc.post(a, {'url': ok, 'permanent': True, 'alias': None, 'expires_at': None})
    sc.post(a, {'alias': 'abc'})
    sc.post(a, {})
    sc.post(a, {'url': None})
    sc.post(a, {'url': 5, 'alias': 'ab', 'expires_at': 'x', 'permanent': 'x', 'zeta': 1, 'beta': None, 'Alpha': 2})
    sc.post(a, {'url': 'ftp://x', 'alias': 'a' * 40, 'expires_at': '2000-01-01T00:00:00Z'})
    sc.post(a, {'url': ok, 'owner': 'me', 'code': 'zzz', 'id': 4})
    sc.post(a, {'url': 'http://' + 'a' * 3000, 'alias': 'api', 'permanent': 3})
    return sc


@case
def create_bodies_and_errors(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    for raw in ['', '{', '[]', '"x"', 'null', '123', 'true', '{"url": "http://a.b/"', '{"url": "http://a.b/"}x', "{'url': 'http://a.b/'}",
                '[{"url": "http://a.b/"}]', '{"url":"http://a.b/"}  \n']:
        sc.req('POST', '/api/links', a, raw=raw)
    for method in ['PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS']:
        sc.req(method, '/api/links', a)
    sc.req('POST', '/api/links/abc', a, json_body={})
    sc.req('PUT', '/api/links/abc/stats', a)
    sc.req('POST', '/api/links/abc/clicks.csv', a)
    sc.req('GET', '/api/admin/links', None)
    sc.req('POST', '/api/admin/links', a)
    sc.req('GET', '/api/nothing', a)
    sc.req('GET', '/api/links/ab', a)
    sc.req('GET', '/api/links/abc/other', a)
    sc.req('GET', '/api/links/' + 'x' * 33, a)
    sc.req('GET', '/api/links/abc/', a)
    sc.req('GET', '/api/links/', a)
    sc.req('GET', '/api/links/a$c', a)
    return sc


@case
def link_view_shape_and_host_header(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    for index, host in enumerate(['sho.rt', 'LOCALHOST:8080', 'short.example.com', '127.0.0.1:9', 'My.Host']):
        sc.post(a, {'url': 'https://example.com/x%d' % index, 'alias': 'Mix%dCase' % index}, host=host)
        sc.get(a, '/api/links/mix%dcase' % index, host=host)
    sc.post(a, {'url': 'http://example.com/', 'permanent': True, 'expires_at': '2041-01-02T03:04:05Z'}, save='p1', host='gen.host')
    sc.get(a, '/api/links/' + gen('p1'), host='gen.host')
    sc.get(a, '/api/links', host='list.host')
    sc.post(a, {'url': 'http://example.com/', 'alias': None, 'expires_at': None, 'permanent': False}, save='p2')
    return sc


# --------------------------------------------------------------------------------------------- generated codes, collisions
@case
def generated_codes_are_unique(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    for index in range(120):
        sc.post(a if index % 3 else sc.admin, {'url': 'http://example.com/%d' % index}, save='g%d' % index)
    sc.get(sc.admin, '/api/admin/links?sort=created_at&order=asc')
    for index in range(0, 120, 17):
        sc.hit(gen('g%d' % index))
    sc.burst('codes', 20, sc.admin, {'url': 'http://example.com/burst'})
    return sc


@case
def alias_collisions_and_reuse(rng, name):
    sc = Scenario(rng, name)
    a, b = token(rng), token(rng)
    u = 'http://example.com/'
    sc.post(a, {'url': u, 'alias': 'MyLink'})
    for alias in ['mylink', 'MYLINK', 'myLink', 'MyLink2']:
        sc.post(b, {'url': u + 'b', 'alias': alias})
    sc.post(a, {'url': u + 'again', 'alias': 'mylink'})
    for path in ['/api/links/mylink', '/api/links/MYLINK', '/api/links/MyLink']:
        sc.get(a, path)
    sc.get(b, '/api/links/mylink')
    sc.hit('mYlInK')
    sc.req('DELETE', '/api/links/MYLINK', a)
    sc.get(a, '/api/links/mylink')
    sc.post(b, {'url': u + 'reuse', 'alias': 'mylink'})
    sc.get(b, '/api/links/MyLink')
    sc.hit('mylink')
    sc.post(a, {'url': u, 'alias': 'MYLINK'})
    sc.post(a, {'url': 'bad', 'alias': 'mylink'})
    sc.post(a, {'url': u, 'alias': 'Zz9'}, save='x1')
    sc.post(a, {'url': u}, save='x2')
    sc.burst('alias', 10, a, {'url': u + 'race', 'alias': 'RaceAlias'})
    sc.get(a, '/api/links/racealias')
    sc.req('GET', '/api/links?limit=100', a)
    return sc


# --------------------------------------------------------------------------------------------- redirects
@case
def redirect_status_and_cache_headers(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    u = 'https://Example.com/Landing?utm_source=a&id=7'
    sc.post(a, {'url': u, 'alias': 'temp1'})
    sc.post(a, {'url': u, 'alias': 'perm1', 'permanent': True})
    for code in ['temp1', 'perm1', 'TEMP1', 'Perm1']:
        sc.hit(code)
        sc.hit(code, method='HEAD')
    sc.req('PATCH', '/api/links/temp1', a, json_body={'permanent': True})
    sc.hit('temp1')
    sc.req('PATCH', '/api/links/perm1', a, json_body={'permanent': False})
    sc.hit('perm1')
    sc.get(a, '/api/links/perm1')
    sc.get(a, '/api/links/temp1')
    sc.hit('temp1', ua='Mozilla/5.0', ref='https://x.example/page')
    sc.get(a, '/api/links/temp1')
    return sc


@case
def redirect_expiry_boundaries(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    u = 'http://example.com/e'
    expires = sc.t + 100
    stamp = model.epoch_to_iso(expires)
    sc.post(a, {'url': u, 'alias': 'exp1', 'expires_at': stamp}, dt=0)
    sc.post(a, {'url': u, 'alias': 'exp2', 'expires_at': stamp, 'permanent': True}, dt=0)
    for at in (expires - 50, expires - 1, expires, expires + 1, expires + 5000):
        sc.hit('exp1', at=at)
        sc.hit('exp2', at=at, method='HEAD')
        sc.get(a, '/api/links/exp1', at=at)
    sc.get(a, '/api/links/exp2/stats', at=expires + 1)
    sc.req('PATCH', '/api/links/exp1', a, json_body={'disabled': True})
    sc.hit('exp1')
    sc.req('PATCH', '/api/links/exp1', a, json_body={'disabled': False, 'expires_at': model.epoch_to_iso(sc.t + 3600)})
    sc.hit('exp1')
    sc.get(a, '/api/links/exp1')
    sc.hit('exp1', dt=3600)
    sc.hit('exp1', dt=1)
    sc.req('PATCH', '/api/links/exp1', a, json_body={'expires_at': None})
    sc.hit('exp1', dt=100000)
    sc.get(a, '/api/links/exp1')
    return sc


@case
def redirect_disabled_and_missing(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    u = 'http://example.com/d'
    sc.post(a, {'url': u, 'alias': 'dis1'})
    sc.hit('dis1')
    sc.req('PATCH', '/api/links/dis1', a, json_body={'disabled': True})
    sc.hit('dis1')
    sc.hit('dis1', method='HEAD')
    sc.get(a, '/api/links/dis1')
    sc.get(a, '/api/links/dis1/stats')
    sc.req('PATCH', '/api/links/dis1', a, json_body={'disabled': False})
    sc.hit('dis1')
    sc.post(a, {'url': u, 'alias': 'dis2', 'expires_at': model.epoch_to_iso(sc.t + 10)})
    sc.req('PATCH', '/api/links/dis2', a, json_body={'disabled': True})
    sc.hit('dis2', dt=100)
    sc.get(a, '/api/links/dis2')
    sc.req('PATCH', '/api/links/dis2', a, json_body={'disabled': False})
    sc.hit('dis2')
    sc.get(a, '/api/links/dis2')
    for path in ['/nope', '/ab', '/a', '/api', '/API', '/admin2', '/Health', '/robots', '/abc/', '/abc/def', '/dis1/', '/' + 'x' * 33, '/a$c',
                 '/dis1?x=1', '/DIS1?utm_source=z']:
        sc.req('GET', path, None)
    sc.req('POST', '/dis1', None)
    sc.req('DELETE', '/dis1', None)
    sc.req('PUT', '/dis1', None)
    sc.req('OPTIONS', '/dis1', None)
    sc.get(a, '/api/links/dis1')
    return sc


@case
def static_routes_and_methods(rng, name):
    sc = Scenario(rng, name)
    for path in ['/health', '/admin', '/admin.js']:
        sc.req('GET', path, None)
        sc.req('POST', path, None)
        sc.req('DELETE', path, None)
    sc.req('HEAD', '/health', None)
    sc.req('GET', '/health/', None)
    sc.req('GET', '/Admin', None)
    sc.req('GET', '/admin/', None)
    sc.req('GET', '/static', None)
    sc.req('GET', '/static/app.js', None)
    sc.req('GET', '/health', 'tok_' + 'x' * 10)
    sc.req('GET', '/admin?token=' + sc.admin, None)
    return sc


@case
def auth_header_forms(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    forms = ['Bearer %s' % a, 'bearer %s' % a, 'BEARER %s' % a, 'BeArEr %s' % a, 'Bearer  %s' % a, 'Basic %s' % a, 'Bearer',
             'Bearer ' + 'x' * 7, 'Bearer ' + 'x' * 8, 'Bearer ' + 'x' * 64, 'Bearer ' + 'x' * 65, 'Bearer ab-cd_EF', 'Bearer ab.cd.efgh',
             'Bearer ab+cdefgh', 'Bearer ab=cdefgh', 'Bearer abc/defgh', 'Token %s' % a, a, 'Bearer: %s' % a, 'Bearer %s extra' % a,
             'Bearer ' + 'A_-' * 10, 'Bearer ' + '0' * 64, '']
    for form in forms:
        sc.req('GET', '/api/links', auth_raw=form)
    sc.req('GET', '/api/links', None)
    sc.req('POST', '/api/links', None, json_body={'url': 'http://a.b/'})
    sc.req('GET', '/api/links/abc/stats', None)
    sc.req('GET', '/api/admin/links', 'short')
    sc.req('GET', '/api/admin/links', auth_raw='Bearer ' + sc.admin.upper())
    sc.req('GET', '/api/admin/links', sc.admin)
    return sc


# --------------------------------------------------------------------------------------------- rate limit
def rate_scenario(rng, name, limit, window, plan):
    sc = Scenario(rng, name, limit=limit, window=window)
    a, b = token(rng), token(rng)
    align(sc, rng.randint(1, max(1, window - 2)))
    plan(sc, a, b)
    return sc


@case
def rate_limit_headers_and_exhaustion(rng, name):
    def plan(sc, a, b):
        for index in range(7):
            sc.get(a, '/api/links', dt=0)
        sc.get(b, '/api/links', dt=0)
        sc.post(b, {'url': 'bad'}, dt=0)
        sc.get(b, '/api/links/zzz', dt=0)
        sc.req('GET', '/api/links', None, dt=0)
        sc.req('GET', '/api/nothing', a, dt=0)
        sc.req('PUT', '/api/links', a, dt=0)
        sc.hit('abc', dt=0)
        sc.req('GET', '/health', None, dt=0)
        sc.req('GET', '/admin', None, dt=0)
        for index in range(30):
            sc.get(sc.admin, '/api/links', dt=0)
        sc.get(a, '/api/links', dt=0)
        sc.req('GET', '/api/links', sc.admin, dt=0)
        sc.req('GET', '/api/admin/links', b, dt=0)
        sc.req('GET', '/api/admin/links', sc.admin, dt=0)
    return rate_scenario(rng, name, 5, 60, plan)


@case
def rate_limit_window_boundaries(rng, name):
    def plan(sc, a, b):
        window = sc.config['window']
        start = (sc.t // window) * window
        for index in range(5):
            sc.get(a, '/api/links', dt=0)
        sc.get(a, '/api/links', at=start + window - 1)
        sc.get(a, '/api/links', at=start + window - 1)
        sc.get(a, '/api/links', at=start + window)
        sc.get(a, '/api/links', at=start + window)
        sc.get(a, '/api/links', at=start + window)
        sc.get(a, '/api/links', at=start + window + 1)
        sc.get(b, '/api/links', at=start + 2 * window - 1)
        sc.get(b, '/api/links', at=start + 2 * window)
        sc.get(a, '/api/links', at=start + 2 * window)
        sc.get(a, '/api/links', at=start + 2 * window)
        sc.get(a, '/api/links', at=start + 10 * window + 3)
    return rate_scenario(rng, name, 3, 7, plan)


@case
def rate_limit_one_per_second(rng, name):
    def plan(sc, a, b):
        start = sc.t
        for offset in range(0, 6):
            sc.get(a, '/api/links', at=start + offset)
            sc.get(a, '/api/links', at=start + offset)
        sc.get(b, '/api/links', at=start + 2)
    return rate_scenario(rng, name, 1, 1, plan)


@case
def rate_limit_hour_window_epoch_alignment(rng, name):
    def plan(sc, a, b):
        window = 3600
        base = (sc.t // window) * window
        for at in (base + 5, base + 1800, base + 3599, base + 3600, base + 3601, base + 7199, base + 7200, base + 7201):
            for _ in range(3):
                sc.get(a, '/api/links', at=at)
        sc.post(a, {'url': 'http://a.b/', 'alias': 'hrx'}, at=base + 86400 + 10)
        sc.req('GET', '/api/links/hrx', a, at=base + 86400 + 11)
        sc.req('GET', '/api/links/hrx', a, at=base + 86400 + 12)
    return rate_scenario(rng, name, 2, 3600, plan)


@case
def rate_limit_counts_every_outcome(rng, name):
    def plan(sc, a, b):
        sc.post(a, {'url': 'http://a.b/', 'alias': 'ctl'}, dt=0)             # 201
        sc.post(a, {'url': 'http://a.b/', 'alias': 'ctl'}, dt=0)             # 409
        sc.post(a, {'url': 'nope'}, dt=0)                                    # 422
        sc.req('POST', '/api/links', a, raw='{', dt=0)                       # 400
        sc.get(b, '/api/links/ctl', dt=0)                                    # 404 foreign
        sc.req('DELETE', '/api/links/ctl', b, dt=0)                          # 404
        sc.get(a, '/api/links?cursor=zz', dt=0)                              # 400
        sc.get(a, '/api/links/ctl/stats?from=bad', dt=0)                     # 422
        sc.req('PATCH', '/api/links/ctl', a, json_body={'disabled': 1}, dt=0)  # 422
        sc.get(a, '/api/links/ctl/clicks.csv', dt=0)
        sc.get(a, '/api/links/ctl', dt=0)
        sc.get(a, '/api/links/ctl', dt=0)
        sc.req('GET', '/api/admin/links', a, dt=0)
        sc.req('DELETE', '/api/links/ctl', a, dt=0)
        sc.req('DELETE', '/api/links/ctl', a, dt=0)
        sc.req('GET', '/api/admin/links', a, dt=0)
        for _ in range(3):
            sc.hit('ctl', dt=0)
    return rate_scenario(rng, name, 12, 30, plan)


@case
def rate_limit_state_survives_restart(rng, name):
    def plan(sc, a, b):
        for _ in range(4):
            sc.get(a, '/api/links', dt=0)
        sc.get(b, '/api/links', dt=0)
        sc.restart('kill')
        sc.get(a, '/api/links', dt=0)
        sc.get(a, '/api/links', dt=0)
        sc.get(b, '/api/links', dt=0)
        sc.restart('term')
        sc.get(a, '/api/links', dt=0)
        sc.get(b, '/api/links', dt=0)
        start = (sc.t // 30) * 30
        sc.get(a, '/api/links', at=start + 30)
        sc.restart('kill')
        sc.get(a, '/api/links', at=start + 30)
        sc.get(b, '/api/links', at=start + 31)
    return rate_scenario(rng, name, 6, 30, plan)


@case
def rate_limit_many_tokens(rng, name):
    sc = Scenario(rng, name, limit=3, window=20)
    align(sc, 4)
    tokens = [token(rng) for _ in range(6)]
    for round_ in range(5):
        for t in tokens:
            sc.get(t, '/api/links', dt=0)
    sc.advance(20)
    for t in tokens[:3]:
        sc.get(t, '/api/links', dt=0)
    return sc


# --------------------------------------------------------------------------------------------- ownership, listing, patch
def make_links(sc, tokens, count, prefix='L'):
    for index in range(count):
        sc.post(tokens[index % len(tokens)] if len(tokens) > 1 else tokens[0],
                {'url': 'http://example.com/%s/%d' % (prefix, index), 'alias': '%s%02d' % (prefix, index)})


@case
def ownership_isolation_and_admin_access(rng, name):
    sc = Scenario(rng, name)
    a, b = token(rng), token(rng)
    sc.post(a, {'url': 'http://example.com/a', 'alias': 'Aone'})
    sc.post(b, {'url': 'http://example.com/b', 'alias': 'Bone'})
    sc.hit('aone', ua=UA_DESKTOP)
    for method, path, body in [('GET', '/api/links/aone', None), ('GET', '/api/links/aone/stats', None), ('GET', '/api/links/aone/clicks.csv', None),
                               ('PATCH', '/api/links/aone', {'disabled': True}), ('PATCH', '/api/links/aone', 'bad'), ('DELETE', '/api/links/aone', None)]:
        if isinstance(body, dict):
            sc.req(method, path, b, json_body=body)
        elif body:
            sc.req(method, path, b, raw=body)
        else:
            sc.req(method, path, b)
    sc.get(a, '/api/links')
    sc.get(b, '/api/links')
    sc.get(sc.admin, '/api/links')
    sc.get(sc.admin, '/api/links/aone')
    sc.get(sc.admin, '/api/links/BONE/stats')
    sc.get(sc.admin, '/api/links/aone/clicks.csv')
    sc.req('PATCH', '/api/links/aone', sc.admin, json_body={'disabled': True})
    sc.hit('aone')
    sc.get(a, '/api/links/aone')
    sc.req('DELETE', '/api/links/bone', sc.admin)
    sc.get(b, '/api/links')
    sc.get(sc.admin, '/api/admin/links')
    sc.get(a, '/api/admin/links')
    sc.post(sc.admin, {'url': 'http://example.com/adm', 'alias': 'admlink'})
    sc.get(a, '/api/links/admlink')
    sc.get(sc.admin, '/api/links')
    return sc


@case
def pagination_cursors_and_limits(rng, name):
    sc = Scenario(rng, name)
    a, b = token(rng), token(rng)
    for index in range(31):
        sc.post(a if index % 4 else b, {'url': 'http://example.com/p%d' % index, 'alias': 'P%02d' % index})
    sc.req('DELETE', '/api/links/P03', sc.admin)
    sc.post(a, {'url': 'http://example.com/new', 'alias': 'P03'})
    sc.get(a, '/api/links')

    def walk(tok, limit):
        path = '/api/links?limit=%d' % limit
        for _ in range(60):
            sc.get(tok, path)
            cursor = sc.expected[-1]['body']['next_cursor']
            if cursor is None:
                return
            path = '/api/links?limit=%d&cursor=%s' % (limit, cursor)
    for limit in (1, 4, 7, 23, 24, 100):
        walk(a, limit)
    walk(b, 3)
    sc.get(a, '/api/links?limit=3')
    first = sc.expected[-1]['body']['next_cursor']
    sc.req('DELETE', '/api/links/' + sc.expected[-1]['body']['items'][-1]['code'], a)
    sc.get(a, '/api/links?limit=3&cursor=' + first)
    sc.get(a, '/api/links?cursor=' + first + '&cursor=c0&limit=2&limit=50')
    sc.get(a, '/api/links?cursor=c0')
    sc.get(a, '/api/links?cursor=c9999999')
    sc.get(a, '/api/links?cursor=c0&limit=100')
    for cursor in ['', 'c', 'x1', 'C1', 'c01', 'c-1', 'c1.5', 'c+1', '1', 'c1%20', 'cc1', 'c%31', 'c12abc', 'c99999999999999999999']:
        sc.get(a, '/api/links?cursor=' + cursor)
    for limit in ['0', '101', '-1', '-0', 'abc', '1.5', '+5', '05', '', '1e1', '100', '1', '%205', '999999999999999999999']:
        sc.get(a, '/api/links?limit=' + limit)
    sc.get(a, '/api/links?cursor=bad&limit=bad')
    sc.get(a, '/api/links?limit=bad&cursor=c1')
    sc.post(a, {'url': 'http://example.com/after', 'alias': 'AfterAll'})
    sc.get(a, '/api/links?limit=100&cursor=' + first)
    sc.post(a, {'url': 'http://example.com/tmp', 'alias': 'TmpLast'})
    sc.req('DELETE', '/api/links/tmplast', a)
    sc.post(a, {'url': 'http://example.com/next', 'alias': 'NextLast'})
    sc.post(a, {'url': 'http://example.com/next2', 'alias': 'NextLast2'})
    walk(a, 1)
    return sc


@case
def patch_semantics_and_validation(rng, name):
    sc = Scenario(rng, name)
    a, b = token(rng), token(rng)
    u = 'http://example.com/patch'
    sc.post(a, {'url': u, 'alias': 'pat1', 'expires_at': model.epoch_to_iso(sc.t + 5000)})
    sc.req('PATCH', '/api/links/pat1', a, json_body={})
    sc.req('PATCH', '/api/links/PAT1', a, json_body={'permanent': True})
    sc.req('PATCH', '/api/links/pat1', a, json_body={'disabled': True, 'permanent': False})
    sc.req('PATCH', '/api/links/pat1', a, json_body={'disabled': False, 'expires_at': None})
    sc.req('PATCH', '/api/links/pat1', a, json_body={'expires_at': model.epoch_to_iso(sc.t + 99)})
    for body in [{'disabled': 1}, {'disabled': None}, {'permanent': 'yes'}, {'permanent': None}, {'expires_at': 5}, {'expires_at': 'soon'},
                 {'expires_at': model.epoch_to_iso(sc.t - 5)}, {'expires_at': model.epoch_to_iso(sc.t)},
                 {'url': 'http://other.example/'}, {'alias': 'new'}, {'code': 'new'}, {'clicks': 3}, {'status': 'expired'},
                 {'zeta': 1, 'disabled': 'x', 'alpha': 2, 'expires_at': 'x', 'permanent': 7}]:
        sc.req('PATCH', '/api/links/pat1', a, json_body=body)
    for raw in ['', '[]', 'null', '{', '"x"', '5']:
        sc.req('PATCH', '/api/links/pat1', a, raw=raw)
    sc.req('PATCH', '/api/links/missing', a, raw='{')
    sc.req('PATCH', '/api/links/pat1', b, raw='{')
    sc.req('PATCH', '/api/links/pat1', b, json_body={'disabled': True})
    sc.get(a, '/api/links/pat1')
    sc.req('PUT', '/api/links/pat1', a, json_body={})
    sc.req('POST', '/api/links/pat1', a, json_body={})
    sc.req('DELETE', '/api/links/pat1', a)
    sc.req('DELETE', '/api/links/pat1', a)
    sc.req('PATCH', '/api/links/pat1', a, json_body={})
    sc.req('GET', '/api/links/pat1/stats', a)
    sc.req('GET', '/api/links/pat1/clicks.csv', a)
    return sc


@case
def expiry_status_over_time(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    t0 = sc.t
    for index, offset in enumerate((10, 60, 3600, 86400)):
        sc.post(a, {'url': 'http://example.com/x%d' % index, 'alias': 'ex%d' % index, 'expires_at': model.epoch_to_iso(t0 + offset)}, at=t0 + index)
    sc.post(a, {'url': 'http://example.com/never', 'alias': 'ex9'}, at=t0 + 5)
    for at in (t0 + 9, t0 + 10, t0 + 11, t0 + 59, t0 + 60, t0 + 3599, t0 + 3600, t0 + 86399, t0 + 86400, t0 + 90000):
        sc.get(a, '/api/links', at=at)
    sc.req('PATCH', '/api/links/ex0', a, json_body={'disabled': True}, at=t0 + 100000)
    sc.get(a, '/api/links/ex0', at=t0 + 100001)
    sc.req('PATCH', '/api/links/ex1', a, json_body={'expires_at': model.epoch_to_iso(t0 + 200000)}, at=t0 + 100002)
    sc.get(a, '/api/links/ex1', at=t0 + 100003)
    sc.hit('ex1', at=t0 + 100004)
    sc.hit('ex2', at=t0 + 100004)
    sc.get(a, '/api/links/ex2/stats', at=t0 + 100005)
    return sc


# --------------------------------------------------------------------------------------------- analytics
REFERRERS = ['', 'https://www.Google.com/search?q=x', 'http://News.Example.org:8080/a/b', 'HTTPS://UPPER.COM/', 'https://user:pw@host.example:443/p',
             'https://a@b@c.example/x', 'ftp://files.example/', 'not a url', '//proto.relative/x', 'http://', 'https://?x=1', 'http://host.example',
             'http://host.example?q=1', 'http://host.example#frag', 'https://HOST.example:/x', 'https://127.0.0.1:3000/x', 'http://[::1]:80/x',
             'http://sub.domain.example.com./x', 'https:/one.slash', 'httpx://bad.example/', 'javascript:alert(1)', 'http://a.b/,"quoted",x',
             '=HYPERLINK("http://evil.example")', '+1+1', '-2+3', '@cmd', 'https://ok.example/path?utm_source=x&y="1"', 'http://ex.example/a\tb',
             'http://x.example:99999/', 'HtTp://MiXeD.CaSe.example/', 'http://host.example:80:80/']
USER_AGENTS = [None, '', 'Mozilla/5.0 (Windows NT 10.0) Chrome/120', 'Mozilla/5.0 (iPhone; CPU iPhone OS 17) Safari', 'Mozilla/5.0 (Linux; Android 14) Mobile Safari',
               'Googlebot/2.1 (+http://www.google.com/bot.html)', 'Mozilla/5.0 (compatible; Googlebot/2.1)', 'curl/8.4.0', 'Wget/1.21', 'python-requests/2.31',
               'Mozilla/5.0 (iPad; CPU OS 17) AppleWebKit', 'Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)',
               'Mozilla/5.0 (X11; Linux) Mobile Googlebot', 'Opera/9.80 (J2ME/MIDP; Opera Mini/9) Presto', 'Yahoo! Slurp', 'SomeCrawler/1.0', 'SPIDER-X', 'Dalvik/2.1.0 (Linux; U; Android 9)',
               'MOBILE', 'MOZILLA', 'ELinks/0.13', 'Lynx/2.8', 'Mozilla/4.0', 'Java/17', 'okhttp/4.9', 'robot', 'Robotics Club', 'Android', 'iphone']


@case
def stats_by_utc_day_with_boundaries(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    day0 = (sc.t // 86400) * 86400 + 86400  # a UTC midnight in the future of the first request
    sc.t = day0 + 5 * 3600
    sc.post(a, {'url': 'http://example.com/s', 'alias': 'stat1'})
    sc.post(a, {'url': 'http://example.com/t', 'alias': 'stat2'}, at=day0 + 5 * 3600 + 1)
    times = [day0 + 6 * 3600, day0 + 86399, day0 + 86400, day0 + 86400, day0 + 86400 + 43200, day0 + 2 * 86400 - 1, day0 + 2 * 86400,
             day0 + 4 * 86400 + 1, day0 + 4 * 86400 + 86399]
    for index, at in enumerate(times):
        sc.hit('stat1', at=at, ref=REFERRERS[index % 6], ua=USER_AGENTS[index % 8])
    sc.hit('stat2', at=day0 + 86400 + 5)
    last = day0 + 5 * 86400 + 3 * 3600
    sc.get(a, '/api/links/stat1/stats', at=last)
    sc.get(a, '/api/links/stat2/stats', at=last)
    d = lambda k: model.day_of(day0 + k * 86400).isoformat()  # noqa: E731
    for query in ['?from=%s' % d(1), '?to=%s' % d(1), '?from=%s&to=%s' % (d(1), d(1)), '?from=%s&to=%s' % (d(0), d(0)),
                  '?from=%s&to=%s' % (d(-3), d(7)), '?from=%s&to=%s' % (d(2), d(1)), '?from=%s&to=%s' % (d(10), d(12)),
                  '?from=%s' % d(9), '?to=%s' % d(-5), '?from=%s&to=%s' % (d(1), d(3)), '?from=%s&from=%s' % (d(1), d(4)),
                  '?to=%s&to=%s&from=%s' % (d(1), d(9), d(0)), '?from=&to=', '?from=%s&to=' % d(1), '?from', '?foo=bar&from=%s' % d(2)]:
        sc.get(a, '/api/links/stat1/stats' + query, at=last)
    return sc


@case
def stats_range_limits_and_date_validation(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    sc.t = model.iso_to_epoch('2031-03-10T10:00:00Z')
    sc.post(a, {'url': 'http://example.com/r', 'alias': 'rng1'})
    sc.hit('rng1', at=model.iso_to_epoch('2031-06-01T00:00:00Z'))
    sc.hit('rng1', at=model.iso_to_epoch('2031-12-31T23:59:59Z'), ref='http://a.example/')
    sc.hit('rng1', at=model.iso_to_epoch('2032-02-29T12:00:00Z'), ref='http://b.example/')
    at = model.iso_to_epoch('2032-03-01T00:00:00Z')
    for query in ['?from=2031-01-01&to=2032-01-01', '?from=2031-01-01&to=2032-01-02', '?from=2032-01-01&to=2032-12-31', '?from=2032-01-01&to=2033-01-01',
                  '?from=2031-03-01&to=2032-02-29', '?from=2031-03-10&to=2032-03-09', '?from=2031-03-10&to=2032-03-10', '?from=2031-03-11&to=2032-03-11',
                  '?to=2032-03-09', '?to=2032-03-10', '?from=2030-01-01', '?from=2031-02-28&to=2031-03-01', '?from=2032-02-28&to=2032-03-01',
                  '?from=2031-02-29', '?from=2031-04-31', '?from=2031-13-01', '?from=2031-00-10', '?from=2031-01-00', '?from=2031-1-1', '?from=31-01-01',
                  '?from=20310101', '?from=2031/01/01', '?from=2031-01-01T00:00:00Z', '?from=%202031-01-01', '?from=2031-01-01%20', '?from=%2B2031-01-01',
                  '?to=2031-02-29', '?to=x', '?from=x&to=y', '?from=2031-05-01&to=2031-04-01', '?from=2031-05-01&to=bad', '?from=bad&to=2031-01-01',
                  '?from=2000-01-01&to=2031-01-01', '?from=0001-01-01&to=0001-01-02', '?from=9999-12-30&to=9999-12-31', '?from=2031-01-01&to=2031-01-01',
                  '?from=%D9%A2%D9%A0%D9%A3%D9%A1-01-01', '?from=2031-01-01&to=2031-12-31&limit=3']:
        sc.get(a, '/api/links/rng1/stats' + query, at=at)
    sc.get(a, '/api/links/rng1/stats', at=model.iso_to_epoch('2032-03-11T00:00:00Z'))
    sc.get(a, '/api/links/rng1/stats', at=model.iso_to_epoch('2032-03-10T23:59:59Z'))
    sc.get(a, '/api/links/rng1/stats', at=model.iso_to_epoch('2033-03-11T00:00:00Z'))
    return sc


@case
def referrer_host_classification(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    sc.post(a, {'url': 'http://example.com/ref', 'alias': 'refs'})
    for index, ref in enumerate(REFERRERS):
        sc.hit('refs', ref=ref if ref != '' or index else None)
    sc.hit('refs')
    sc.hit('refs', ref='')
    for _ in range(4):
        sc.hit('refs', ref='https://www.google.com/x')
    for _ in range(4):
        sc.hit('refs', ref='http://alpha.example/y')
    sc.get(a, '/api/links/refs/stats')
    sc.get(a, '/api/links/refs/clicks.csv')
    return sc


@case
def user_agent_classification(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    sc.post(a, {'url': 'http://example.com/ua', 'alias': 'uas'})
    for agent in USER_AGENTS:
        sc.hit('uas', ua=agent, ref='http://ua.example/')
    sc.hit('uas', ua=UA_DESKTOP, method='HEAD')
    sc.get(a, '/api/links/uas/stats')
    sc.get(a, '/api/links/uas/clicks.csv')
    sc.get(a, '/api/links/uas')
    return sc


@case
def csv_export_exact_format(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    sc.post(a, {'url': 'http://example.com/csv', 'alias': 'CsvLink'})
    sc.get(a, '/api/links/csvlink/clicks.csv')
    t0 = sc.t
    for index, ref in enumerate(REFERRERS):
        sc.hit('csvlink', ref=ref or None, ua=USER_AGENTS[index % len(USER_AGENTS)], at=t0 + 86000 * index // 3)
    sc.get(a, '/api/links/CSVLINK/clicks.csv')
    sc.get(a, '/api/links/csvlink/clicks.csv?x=1')
    sc.req('DELETE', '/api/links/csvlink', a)
    sc.get(a, '/api/links/csvlink/clicks.csv')
    sc.post(a, {'url': 'http://example.com/csv', 'alias': 'csvlink'})
    sc.get(a, '/api/links/csvlink/clicks.csv')
    sc.post(a, {'url': 'http://example.com/csv2', 'alias': 'quote'})
    sc.hit('quote', ref='http://q.example/"a",b')
    sc.hit('quote', ref='http://q.example/a,b')
    sc.hit('quote', ref='"')
    sc.hit('quote', ref='=')
    sc.hit('quote', ref="'=x")
    sc.hit('quote', ref='@x,y')
    sc.hit('quote', ref='-"')
    sc.get(a, '/api/links/quote/clicks.csv')
    return sc


@case
def click_counts_follow_link_lifecycle(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    sc.post(a, {'url': 'http://example.com/life', 'alias': 'life'})
    for _ in range(5):
        sc.hit('life')
    sc.hit('life', method='HEAD')
    sc.get(a, '/api/links/life')
    sc.req('PATCH', '/api/links/life', a, json_body={'disabled': True})
    sc.hit('life')
    sc.get(a, '/api/links/life')
    sc.req('PATCH', '/api/links/life', a, json_body={'disabled': False})
    sc.hit('life')
    sc.get(a, '/api/links')
    sc.req('DELETE', '/api/links/life', a)
    sc.post(a, {'url': 'http://example.com/life2', 'alias': 'life'})
    sc.get(a, '/api/links/life')
    sc.get(a, '/api/links/life/stats')
    sc.get(a, '/api/links/life/clicks.csv')
    sc.burst('clicks', 24, None, code='life')
    sc.get(a, '/api/links/life')
    sc.get(a, '/api/links/life/stats')
    return sc


# --------------------------------------------------------------------------------------------- persistence
def build_state(sc, a, b, prefix=''):
    sc.post(a, {'url': 'http://example.com/1', 'alias': prefix + 'Keep1'})
    sc.post(a, {'url': 'https://example.com/2?utm_a=1&x=1', 'alias': prefix + 'keep2', 'permanent': True})
    sc.post(b, {'url': 'http://example.org/3', 'expires_at': model.epoch_to_iso(sc.t + 7200)}, save=prefix + 'gA')
    sc.post(b, {'url': 'http://example.org/4'}, save=prefix + 'gB')
    sc.post(a, {'url': 'http://example.org/5'}, save=prefix + 'gC')
    for index in range(7):
        sc.hit(prefix + 'keep1', ref=REFERRERS[1 + index % 4], ua=USER_AGENTS[2 + index % 5])
    sc.hit(prefix + 'keep2', ref='http://r.example/')
    sc.hit(gen(prefix + 'gA'), ua=UA_MOBILE)
    sc.req('PATCH', '/api/links/' + prefix + 'keep2', a, json_body={'disabled': True})
    sc.req('PATCH', '/api/links/' + prefix + 'keep1', a, json_body={'expires_at': model.epoch_to_iso(sc.t + 86400 * 2)})
    sc.req('DELETE', '/api/links/' + gen(prefix + 'gB'), b)


def verify_state(sc, a, b, prefix=''):
    sc.get(a, '/api/links')
    sc.get(b, '/api/links')
    sc.get(sc.admin, '/api/admin/links?sort=clicks&order=asc')
    for code in [prefix + 'keep1', prefix + 'keep2', gen(prefix + 'gA'), gen(prefix + 'gB'), gen(prefix + 'gC')]:
        owner = b if 'gA' in code or 'gB' in code else a
        sc.get(owner, '/api/links/' + code)
        sc.get(owner, '/api/links/' + code + '/stats')
        sc.get(owner, '/api/links/' + code + '/clicks.csv')
        sc.hit(code)
    sc.post(a, {'url': 'http://example.com/dup', 'alias': prefix.upper() + 'KEEP1'})
    sc.post(a, {'url': 'http://example.com/dup', 'alias': gen(prefix + 'gB')})


@case
def data_survives_graceful_restart(rng, name):
    sc = Scenario(rng, name)
    a, b = token(rng), token(rng)
    build_state(sc, a, b)
    sc.restart('term')
    verify_state(sc, a, b)
    sc.post(a, {'url': 'http://example.com/more', 'alias': 'more1'})
    sc.get(a, '/api/links?limit=2')
    sc.post(b, {'url': 'http://example.com/more'}, save='gD')
    sc.restart('term')
    sc.get(a, '/api/links?limit=100')
    sc.get(b, '/api/links?limit=100')
    return sc


@case
def data_survives_hard_kill(rng, name):
    sc = Scenario(rng, name)
    a, b = token(rng), token(rng)
    build_state(sc, a, b)
    sc.restart('kill')
    verify_state(sc, a, b)
    sc.restart('kill')
    sc.get(a, '/api/links?limit=100')
    sc.get(b, '/api/links?limit=100')
    sc.get(sc.admin, '/api/admin/links?sort=url&order=asc')
    return sc


@case
def every_write_is_durable_before_the_response(rng, name):
    sc = Scenario(rng, name)
    a = token(rng)
    for index in range(7):
        sc.post(a, {'url': 'http://example.com/w%d' % index, 'alias': 'w%d' % index})
        sc.restart('kill')
        sc.get(a, '/api/links/w%d' % index)
        sc.hit('w%d' % index)
        sc.restart('kill')
        sc.get(a, '/api/links/w%d' % index)
        sc.req('PATCH', '/api/links/w%d' % index, a, json_body={'disabled': index % 2 == 0, 'permanent': True})
        sc.restart('kill')
    sc.req('DELETE', '/api/links/w2', a)
    sc.restart('kill')
    sc.get(a, '/api/links?limit=100')
    sc.post(a, {'url': 'http://example.com/after', 'alias': 'after'})
    sc.get(a, '/api/links?limit=100')
    return sc


# --------------------------------------------------------------------------------------------- admin API
@case
def admin_api_sorting_ties_and_status(rng, name):
    sc = Scenario(rng, name)
    a, b, c = token(rng), token(rng), token(rng)
    aliases = ['bravo', 'Alpha', 'alpha2', 'ALPHA1', '_under', '9nine', 'Zed', 'zed2', 'Mid-dle', 'mid_dle', 'Echo', 'delta']
    rng.shuffle(aliases)
    urls = ['http://b.example/', 'http://a.example/', 'http://A.example/', 'http://a.example/', 'https://a.example/', 'http://a.example/Z',
            'http://a.example/z', 'http://c.example/%7E', 'http://example.com/', 'http://example.com/', 'http://example.com/?a', 'http://example.com/?B']
    t0 = sc.t
    for index, alias in enumerate(aliases):
        body = {'url': urls[index], 'alias': alias}
        if index % 5 == 1:
            body['expires_at'] = model.epoch_to_iso(t0 + 500)
        sc.post([a, b, c][index % 3], body, at=t0 + index * (1 if index % 4 else 0))
    for index, alias in enumerate(aliases):
        for _ in range(index % 4):
            sc.hit(alias.lower(), at=t0 + 20)
    sc.req('PATCH', '/api/links/' + aliases[3], a, json_body={'disabled': True}, at=t0 + 30)
    sc.req('PATCH', '/api/links/' + aliases[7], sc.admin, json_body={'disabled': True}, at=t0 + 31)
    for at in (t0 + 100, t0 + 1000):
        for sort in ('created_at', 'code', 'url', 'clicks', 'status'):
            for order in ('asc', 'desc'):
                sc.get(sc.admin, '/api/admin/links?sort=%s&order=%s' % (sort, order), at=at)
        sc.get(sc.admin, '/api/admin/links', at=at)
        sc.get(sc.admin, '/api/admin/links?sort=clicks', at=at)
        sc.get(sc.admin, '/api/admin/links?order=asc', at=at)
    for query in ['?sort=name', '?sort=', '?sort=CODE', '?order=up', '?order=ASC', '?sort=x&order=y', '?sort=code&order=', '?sort=owner', '?sort=id',
                  '?sort=clicks&sort=code', '?order=asc&order=desc']:
        sc.get(sc.admin, '/api/admin/links' + query)
    sc.get(a, '/api/admin/links')
    sc.get(a, '/api/admin/links?sort=bad')
    sc.get(c, '/api/admin/links?sort=code&order=asc')
    return sc


# --------------------------------------------------------------------------------------------- admin page (browser)
def seed_admin_links(sc, count=7):
    owners = [token(sc.rng) for _ in range(3)]
    aliases = ['Alpha', 'bravo', 'charlie', 'Delta9', 'echo_1', 'FOX-t', 'golf', 'hotel']
    sc.rng.shuffle(aliases)
    for index in range(count):
        sc.post(owners[index % 3], {'url': 'http://example.com/page/%d?x=%d' % (index % 4, index), 'alias': aliases[index]})
    for index in range(count):
        for _ in range((index * 3) % 5):
            sc.hit(aliases[index].lower())
    sc.post(owners[0], {'url': 'http://example.com/soon', 'alias': 'soonexp', 'expires_at': model.epoch_to_iso(sc.t + 50)})
    return aliases[:count] + ['soonexp']


@case
def admin_page_login_sort_and_actions(rng, name):
    sc = Scenario(rng, name)
    codes = seed_admin_links(sc)
    sc.req('GET', '/admin', None)
    sc.ui_step('open')
    sc.ui_step('sort', column='Clicks')
    sc.ui_step('load', token='')
    sc.ui_step('load', token='wrongtoken123')
    sc.ui_step('load', token=sc.admin)
    for column in ['Clicks', 'Clicks', 'Code', 'URL', 'Status', 'Status', 'Created', 'Created', 'Created', 'Code']:
        sc.ui_step('sort', column=column)
    sc.ui_step('toggle', code=codes[0])
    sc.ui_step('toggle', code=codes[0])
    sc.ui_step('toggle', code=codes[2])
    sc.ui_step('delete', code=codes[1], accept=False)
    sc.ui_step('delete', code=codes[1], accept=True)
    sc.ui_step('sort', column='Code')
    sc.ui_step('delete', code=codes[3], accept=True)
    sc.ui_step('load', token='wrongtoken123')
    sc.ui_step('sort', column='Status')
    sc.ui_step('enter', token=sc.admin)
    sc.ui_step('reload')
    sc.ui_step('enter', token=sc.admin, dt=100)
    sc.req('GET', '/api/admin/links', sc.admin)
    sc.hit(codes[4].lower())
    sc.ui_step('load', token=sc.admin)
    return sc


@case
def admin_page_state_and_stale_rows(rng, name):
    sc = Scenario(rng, name)
    codes = seed_admin_links(sc, 5)
    sc.ui_step('open')
    sc.ui_step('load', token=sc.admin)
    sc.req('PATCH', '/api/links/' + codes[0], sc.admin, json_body={'disabled': True})
    sc.ui_step('toggle', code=codes[0])         # page still shows Disable, so it sends disabled=true again
    sc.ui_step('toggle', code=codes[0])
    sc.req('DELETE', '/api/links/' + codes[1], sc.admin)
    sc.ui_step('toggle', code=codes[1])
    sc.ui_step('sort', column='URL')
    sc.post(sc.admin, {'url': 'http://example.com/late', 'alias': 'LateOne'})
    sc.ui_step('sort', column='URL')
    sc.ui_step('delete', code='LateOne', accept=True)
    sc.advance(100)
    sc.ui_step('sort', column='Status')
    sc.ui_step('sort', column='Code', dt=0)
    sc.ui_step('toggle', code='soonexp')
    return sc


@case
def admin_page_escaping_and_empty_states(rng, name):
    sc = Scenario(rng, name)
    sc.ui_step('open')
    sc.ui_step('load', token=sc.admin)
    sc.ui_step('sort', column='Code')
    sc.post(sc.admin, {'url': 'http://example.com/?q=&amp;x=<i>&y="1"', 'alias': 'esc1'})
    sc.ui_step('load', token=sc.admin)
    sc.post(sc.admin, {'url': 'http://example.com/<script>alert(1)</script>#x', 'alias': 'esc2'})
    sc.post(sc.admin, {'url': 'http://example.com/&lt;b&gt;%3Cb%3E', 'alias': 'esc3'})
    sc.ui_step('load', token=sc.admin)
    sc.ui_step('sort', column='URL')
    sc.ui_step('delete', code='esc1', accept=True)
    sc.ui_step('delete', code='esc2', accept=True)
    sc.ui_step('delete', code='esc3', accept=True)
    sc.ui_step('sort', column='Clicks')
    sc.ui_step('load', token='tok_' + 'z' * 8)
    sc.ui_step('load', token=sc.admin)
    return sc


def ui_fuzz(rng, name):
    sc = Scenario(rng, name)
    codes = seed_admin_links(sc, rng.randint(4, 8))
    sc.ui_step('open')
    sc.ui_step('load', token=sc.admin)
    live = list(codes)
    for index in range(26):
        r = rng.random()
        if r < 0.3:
            sc.ui_step('sort', column=rng.choice(['Code', 'URL', 'Status', 'Clicks', 'Created']))
        elif r < 0.45 and sc.ui.get('ok'):
            code = rng.choice(sorted(sc.ui['rendered']))
            sc.ui_step('toggle', code=code)
        elif r < 0.55 and sc.ui.get('ok'):
            code = rng.choice(sorted(sc.ui['rendered']))
            sc.ui_step('delete', code=code, accept=rng.random() < 0.5)
        elif r < 0.7:
            code = 'Z%dq' % index
            sc.post(sc.admin, {'url': random_url(rng) if rng.random() < 0.5 else 'http://example.com/%d' % index, 'alias': code})
        elif r < 0.8 and sc.model.links:
            sc.hit(rng.choice(sc.model.links)['code'], dt=rng.choice([1, 5, 40000, 90000]))
        elif r < 0.85 and sc.model.links:
            sc.req('PATCH', '/api/links/' + rng.choice(sc.model.links)['code'], sc.admin,
                   json_body={'disabled': rng.random() < 0.5})
        elif r < 0.9:
            sc.ui_step('load', token=rng.choice([sc.admin, sc.admin, 'bad_token_12']))
        elif r < 0.95:
            sc.ui_step('reload')
            sc.ui_step('enter', token=sc.admin)
        else:
            sc.advance(rng.choice([30, 4000]))
            sc.ui_step('sort', column=rng.choice(['Status', 'Created']))
    return sc


for letter in 'ab':
    CASES.append(('admin-page-random-walk-' + letter, ui_fuzz))


@case
def admin_page_after_restart(rng, name):
    sc = Scenario(rng, name)
    codes = seed_admin_links(sc, 4)
    sc.ui_step('open')
    sc.ui_step('load', token=sc.admin)
    sc.ui_step('toggle', code=codes[1])
    sc.restart('kill')
    sc.ui_step('open')
    sc.ui_step('enter', token=sc.admin)
    sc.ui_step('sort', column='Clicks')
    sc.ui_step('delete', code=codes[0], accept=True)
    sc.restart('term')
    sc.ui_step('open')
    sc.ui_step('load', token=sc.admin)
    return sc


# --------------------------------------------------------------------------------------------- random API walks
def api_walk(rng, name):
    sc = Scenario(rng, name)
    tokens = [token(rng) for _ in range(3)]
    everyone = tokens + [sc.admin]
    codes = []
    cursor = None
    for index in range(95):
        r = rng.random()
        who = rng.choice(everyone)
        if r < 0.22 or not codes:
            body = {'url': random_url(rng) if rng.random() < 0.35 else 'http://example.com/%s/%d' % (rng.choice(WORDS), index)}
            alias = None
            if rng.random() < 0.55:
                alias = rng.choice(WORDS) + str(rng.randint(0, 12))
                if rng.random() < 0.4:
                    alias = alias.upper()
                body['alias'] = alias
            if rng.random() < 0.3:
                body['expires_at'] = model.epoch_to_iso(sc.t + rng.choice([5, 90, 3600, 3 * 86400]))
            if rng.random() < 0.25:
                body['permanent'] = rng.random() < 0.7
            if rng.random() < 0.07:
                body[rng.choice(['permanent', 'alias', 'expires_at', 'extra'])] = rng.choice([1, 'x', [], False])
            result = sc.post(who, body, save='f%d' % index if alias is None else None, dt=rng.choice([1, 2, 10, 600]))
            if result['status'] == 201:
                codes.append(result['body']['code'] if alias is not None else gen('f%d' % index))
        elif r < 0.5:
            code = rng.choice(codes)
            if not code.startswith('GEN_') and rng.random() < 0.4:
                code = code.swapcase()
            sc.hit(code, ua=rng.choice(USER_AGENTS), ref=rng.choice(REFERRERS) or None, method='GET' if rng.random() < 0.85 else 'HEAD',
                   dt=rng.choice([1, 3, 50, 5000, 40000]))
        elif r < 0.57:
            sc.get(who, '/api/links/' + rng.choice(codes))
        elif r < 0.64:
            body = rng.choice([{'disabled': True}, {'disabled': False}, {'permanent': True}, {'permanent': False}, {},
                               {'expires_at': model.epoch_to_iso(sc.t + rng.choice([-5, 20, 4000, 200000]))}, {'expires_at': None},
                               {'disabled': 'x'}, {'foo': 1}])
            sc.req('PATCH', '/api/links/' + rng.choice(codes), who, json_body=body)
        elif r < 0.68:
            code = rng.choice(codes)
            sc.req('DELETE', '/api/links/' + code, who)
        elif r < 0.78:
            day = model.day_of(sc.t)
            query = ''
            if rng.random() < 0.6:
                low = day - __import__('datetime').timedelta(days=rng.randint(-2, 8))
                high = low + __import__('datetime').timedelta(days=rng.randint(-1, 6))
                query = rng.choice(['?from=%s&to=%s' % (low, high), '?from=%s' % low, '?to=%s' % high])
            sc.get(who, '/api/links/%s/stats%s' % (rng.choice(codes), query))
        elif r < 0.82:
            sc.get(who, '/api/links/%s/clicks.csv' % rng.choice(codes))
        elif r < 0.9:
            path = '/api/links?limit=%d' % rng.choice([1, 2, 3, 5, 100])
            if cursor and rng.random() < 0.8:
                path += '&cursor=' + cursor
            sc.get(who, path)
            body = sc.expected[-1]['body']
            cursor = body.get('next_cursor') if isinstance(body, dict) else None
        elif r < 0.95:
            sc.get(sc.admin if rng.random() < 0.8 else who, '/api/admin/links?sort=%s&order=%s' % (
                rng.choice(['created_at', 'url', 'clicks', 'status']), rng.choice(['asc', 'desc'])))
        elif r < 0.98:
            sc.advance(rng.choice([3600, 86400, 3 * 86400]))
        else:
            sc.restart(rng.choice(['kill', 'term']))
    return sc


for letter in 'abcd':
    CASES.append(('random-api-walk-' + letter, api_walk))
