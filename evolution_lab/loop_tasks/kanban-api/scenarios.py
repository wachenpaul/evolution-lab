"""Hand-written and random scenarios. Every scenario is a function (scenario, rng) that records steps."""
import random

from kanban_harness import NOJSON, UNICODE_WORDS, WORDS

ALL = []


def scenario(function):
    ALL.append((function.__name__.replace('_', '-'), function))
    return function


BAD_VALUES = [None, True, False, 0, -1, 1.5, '', 'x' * 200, [], {}, [1], {'a': 1}, 10 ** 12, '2030-02-30', ' ']


def setup_board(sc, owner='olga', editor='eddie', viewer='vera', outsider='otto', columns=('todo', 'doing', 'done')):
    for name in (owner, editor, viewer, outsider):
        if name:
            sc.user(name)
    board = sc.board(owner, 'Project')
    if editor:
        sc.member(owner, board, editor, 'editor')
    if viewer:
        sc.member(owner, board, viewer, 'viewer')
    cols = [sc.column(owner, board, name) for name in columns]
    return board, cols


# ------------------------------------------------------------------ auth


@scenario
def register_validation(sc, rng):
    r = sc.req
    r('POST', '/register', raw='{not json', expect=400)
    r('POST', '/register', raw='', expect=400)
    r('POST', '/register', [1, 2], expect=400)
    r('POST', '/register', 'text', expect=400)
    r('POST', '/register', {}, expect=422)
    r('POST', '/register', {'username': 'ab', 'password': 'short'}, expect=422)
    r('POST', '/register', {'username': 'a' * 21, 'password': 'p' * 65}, expect=422)
    r('POST', '/register', {'username': 'Alice', 'password': 'longenough'}, expect=422)
    r('POST', '/register', {'username': 'al ice', 'password': 'longenough'}, expect=422)
    r('POST', '/register', {'username': 'al-ice', 'password': 'longenough'}, expect=422)
    r('POST', '/register', {'username': 5, 'password': ['x']}, expect=422)
    r('POST', '/register', {'username': None, 'password': None}, expect=422)
    r('POST', '/register', {'username': 'okname', 'password': 'longenough', 'admin': True, 'age': 3}, expect=422)
    r('POST', '/register', {'username': 'okname', 'password': 'p' * 64, 'extra': 1}, expect=422)
    r('POST', '/register', {'username': 'a_1', 'password': 'p' * 8}, expect=201)
    r('POST', '/register', {'username': 'a_1', 'password': 'another-pass'}, expect=409)
    r('POST', '/register', {'username': 'u' * 20, 'password': 'p' * 64}, expect=201)
    r('POST', '/register', {'username': '___', 'password': 'ü' * 8}, expect=201)
    r('POST', '/register', {'username': 'x' * 3, 'password': 'ü' * 7}, expect=422)
    r('POST', '/login', {'username': 'a_1'}, expect=422)
    r('POST', '/login', {'username': 'a_1', 'password': 5}, expect=422)
    r('POST', '/login', {'username': 'a_1', 'password': 'wrong'}, expect=401)
    r('POST', '/login', {'username': 'nobody', 'password': 'another-pass'}, expect=401)
    r('POST', '/login', {'username': 'a_1', 'password': 'p' * 8}, expect=200)


@scenario
def token_lifecycle(sc, rng):
    sc.user('tina')
    first = sc.tokens['tina']
    sc.req('GET', '/me', auth='tina', expect=200)
    sc.req('GET', '/me', auth_raw='Bearer ' + 'f' * 32, expect=401)
    sc.login('tina')
    sc.req('GET', '/me', auth='tina', expect=200)
    sc.req('POST', '/logout', auth='tina', expect=204)
    sc.req('GET', '/me', auth='tina', expect=401)
    sc.req('POST', '/logout', auth='tina', expect=401)
    sc.login('tina')
    issued = sc.t
    sc.req('GET', '/me', auth='tina', at=issued + 3599, expect=200)
    sc.req('GET', '/me', auth='tina', at=issued + 3600, expect=401)
    sc.req('GET', '/me', auth='tina', at=issued + 4000, expect=401)
    sc.req('POST', '/logout', auth='tina', at=issued + 4001, expect=401)
    sc.req('POST', '/boards', {'name': 'x'}, auth='tina', at=issued + 5000, expect=401)
    sc.login('tina')
    sc.req('GET', '/me', auth='tina', at=sc.t + 1, expect=200)
    sc.login('tina')
    sc.req('GET', '/boards', auth='tina', expect=200)


@scenario
def auth_header_variants(sc, rng):
    sc.user('hank')
    r = sc.req
    r('GET', '/me', expect=401)
    r('GET', '/me', auth_raw='', expect=401)
    r('GET', '/me', auth_raw='Basic dXNlcjpwYXNz', expect=401)
    r('GET', '/me', auth_raw='Bearer', expect=401)
    r('GET', '/me', auth_raw='Bearer ', expect=401)
    r('GET', '/me', auth_raw='Bearer {tok:hank} ', expect=401)
    r('GET', '/me', auth_raw='Bearer  {tok:hank}', expect=401)
    r('GET', '/me', auth_raw='Token {tok:hank}', expect=401)
    r('GET', '/me', auth_raw='{tok:hank}', expect=401)
    r('GET', '/me', auth_raw='bearer {tok:hank}', expect=200)
    r('GET', '/me', auth_raw='BEARER {tok:hank}', expect=200)
    r('GET', '/me', auth_raw='Bearer {TOK:hank}', expect=401)
    r('GET', '/me', auth_raw='Bearer {tok-1:hank}', expect=401)
    r('GET', '/me', auth='hank', headers={'authorization': 'Bearer nonsense'}, expect=401)
    r('POST', '/boards', {'name': 'n'}, expect=401)
    r('POST', '/boards', raw='garbage', expect=401)
    r('GET', '/boards/1', expect=401)
    r('GET', '/cards/1', expect=401)
    r('DELETE', '/cards/1', expect=401)
    r('GET', '/boards/1/activity?limit=0', expect=401)


@scenario
def routing_and_methods(sc, rng):
    sc.user('rita')
    b = sc.board('rita', 'B')
    r = sc.req
    for path in ('/', '/boards/', '/boards/%d/' % b, '/me/', '/board', '/boards/abc', '/boards/-1', '/boards/01',
                 '/boards/%d/columns/x' % b, '/cards', '/cards/1/move/', '/login/x', '/boards/%d/unknown' % b,
                 '/BOARDS', '/boards//1', '/boards/1.0', '/boards/%2F'):
        r('GET', path, auth='rita', expect=404)
    r('POST', '/nothing', {}, expect=404)
    r('GET', '/boards/0', auth='rita', expect=404)
    r('GET', '/boards/%d' % (b + 50), auth='rita', expect=404)
    r('GET', '/boards/99999999999999999999', auth='rita', expect=404)
    for method, path in (('PUT', '/boards'), ('DELETE', '/boards'), ('PATCH', '/boards'), ('GET', '/register'),
                         ('DELETE', '/login'), ('PUT', '/boards/%d' % b), ('POST', '/boards/%d' % b),
                         ('GET', '/boards/%d/columns' % b), ('GET', '/boards/%d/columns/1' % b),
                         ('PUT', '/boards/%d/members' % b), ('GET', '/boards/%d/members/1' % b),
                         ('POST', '/boards/%d/cards' % b), ('POST', '/boards/%d/activity' % b),
                         ('GET', '/cards/1/move'), ('PUT', '/cards/1'), ('POST', '/cards/1'), ('POST', '/me'),
                         ('GET', '/logout'), ('DELETE', '/me'), ('OPTIONS', '/boards'), ('GET', '/boards/1/columns/1/cards')):
        r(method, path, auth='rita', expect=405)
        r(method, path, expect=405)  # routing happens before authentication
    r('GET', '/unknown', expect=404)
    r('GET', '/me?x=1&y=2', auth='rita', expect=200)
    r('GET', '/boards?foo=bar&limit=5&limit=1', auth='rita', expect=200)


# ------------------------------------------------------------------ boards, members and roles


@scenario
def boards_crud_and_visibility(sc, rng):
    for name in ('ann', 'ben'):
        sc.user(name)
    r = sc.req
    r('POST', '/boards', {}, auth='ann', expect=422)
    r('POST', '/boards', {'name': ''}, auth='ann', expect=422)
    r('POST', '/boards', {'name': 'n' * 51}, auth='ann', expect=422)
    r('POST', '/boards', {'name': 'n' * 50, 'extra': 1}, auth='ann', expect=422)
    r('POST', '/boards', {'name': 7}, auth='ann', expect=422)
    r('POST', '/boards', raw='[]', auth='ann', expect=400)
    a = sc.board('ann', 'Ann board')
    b = sc.board('ben', 'Über \U0001f600')
    r('GET', '/boards', auth='ann', expect=200)
    r('GET', '/boards/%d' % a, auth='ann', expect=200)
    r('GET', '/boards/%d' % a, auth='ben', expect=404)
    r('PATCH', '/boards/%d' % a, {'name': 'x'}, auth='ben', expect=404)
    r('DELETE', '/boards/%d' % a, auth='ben', expect=404)
    r('PATCH', '/boards/%d' % a, {'name': ''}, auth='ann', expect=422)
    r('PATCH', '/boards/%d' % a, {'name': None}, auth='ann', expect=422)
    r('PATCH', '/boards/%d' % a, {'nme': 'x', 'name': 'y' * 51}, auth='ann', expect=422)
    r('PATCH', '/boards/%d' % a, {}, auth='ann', expect=200)
    r('PATCH', '/boards/%d' % a, {'name': 'Ann board'}, auth='ann', expect=200)
    r('PATCH', '/boards/%d' % a, {'name': 'Renamed'}, auth='ann', expect=200)
    r('PATCH', '/boards/%d' % a, {'name': 'Renamed again'}, auth='ann', expect=200)
    r('GET', '/boards/%d/activity' % a, auth='ann', expect=200)
    sc.member('ann', a, 'ben', 'viewer')
    r('GET', '/boards', auth='ben', expect=200)
    r('PATCH', '/boards/%d' % a, {'name': 'viewer rename'}, auth='ben', expect=403)
    r('DELETE', '/boards/%d' % a, auth='ben', expect=403)
    r('PATCH', '/boards/%d/members/%d' % (a, 2), {'role': 'editor'}, auth='ben', expect=403)
    r('DELETE', '/boards/%d' % a, auth='ann', expect=204)
    r('GET', '/boards/%d' % a, auth='ann', expect=404)
    r('GET', '/boards/%d' % a, auth='ben', expect=404)
    r('DELETE', '/boards/%d' % a, auth='ann', expect=404)
    r('GET', '/boards', auth='ben', expect=200)
    c = sc.board('ann', 'after delete')
    assert c == b + 1


@scenario
def boards_pagination(sc, rng):
    sc.user('pat')
    sc.user('quin')
    ids = []
    for index in range(23):
        owner = 'pat' if index % 3 else 'quin'
        board = sc.board(owner, 'board %d' % index)
        ids.append((board, owner))
        if owner == 'quin' and index % 2:
            sc.member('quin', board, 'pat', rng.choice(['viewer', 'editor']))
    r = sc.req
    r('GET', '/boards', auth='pat')
    cursor = None
    for size in (1, 5, 7, 100):
        cursor = None
        for _ in range(30):
            query = '?limit=%d' % size + ('&cursor=' + cursor if cursor else '')
            response = r('GET', '/boards' + query, auth='pat', expect=200)
            cursor = response.body['next_cursor']
            if cursor is None:
                break
    mine = [b for b, o in ids if o == 'pat']
    r('GET', '/boards?limit=%d' % len(mine), auth='pat', expect=200)
    r('GET', '/boards?limit=%d' % (len(mine) - 1), auth='pat', expect=200)
    r('GET', '/boards?cursor=c0', auth='pat', expect=200)
    r('GET', '/boards?cursor=c%d&limit=3' % mine[2], auth='pat', expect=200)
    r('GET', '/boards?cursor=c%d&limit=3' % (mine[2] + 1), auth='pat', expect=200)
    r('GET', '/boards?cursor=c99999', auth='pat', expect=200)
    for bad in ('limit=0', 'limit=101', 'limit=-3', 'limit=abc', 'limit=', 'limit=1.5', 'limit=%2B5', 'limit=007',
                'limit=0&cursor=bad'):
        r('GET', '/boards?' + bad, auth='pat')
    for bad in ('cursor=', 'cursor=5', 'cursor=c', 'cursor=c-1', 'cursor=c01', 'cursor=C5', 'cursor=c5x', 'cursor=cc5'):
        r('GET', '/boards?' + bad, auth='pat')
    first = r('GET', '/boards?limit=4', auth='pat').body
    sc.req('DELETE', '/boards/%d' % first['items'][-1]['id'], auth='pat')
    r('GET', '/boards?limit=4&cursor=' + first['next_cursor'], auth='pat', expect=200)
    sc.board('pat', 'late')
    r('GET', '/boards?limit=100', auth='pat', expect=200)


ACTIONS_FOR_MATRIX = [
    ('GET', '/boards/{b}', None, None),
    ('PATCH', '/boards/{b}', {'name': 'renamed by role'}, None),
    ('GET', '/boards/{b}/members', None, None),
    ('POST', '/boards/{b}/members', {'username': 'newbie', 'role': 'viewer'}, None),
    ('PATCH', '/boards/{b}/members/{viewer}', {'role': 'editor'}, None),
    ('POST', '/boards/{b}/columns', {'name': 'matrix col'}, None),
    ('PATCH', '/boards/{b}/columns/{c0}', {'name': 'matrix renamed'}, None),
    ('DELETE', '/boards/{b}/columns/{c2}', None, None),
    ('POST', '/boards/{b}/columns/{c0}/cards', {'title': 'by role'}, None),
    ('GET', '/boards/{b}/cards', None, None),
    ('GET', '/boards/{b}/activity', None, None),
    ('GET', '/cards/{card}', None, None),
    ('PATCH', '/cards/{card}', {'title': 'edited by role'}, 'match'),
    ('POST', '/cards/{card}/move', {'column_id': '{c1}'}, 'match'),
    ('PATCH', '/cards/{card}', {'title': 'no precondition'}, None),
    ('DELETE', '/cards/{card}', None, 'match'),
]


def run_matrix(sc, actor):
    board, cols = setup_board(sc)
    sc.user('newbie')
    card = sc.card('olga', board, cols[0], 'seed card').body['id']
    sc.req('GET', '/cards/%d' % card, auth='olga', expect=200)
    sub = {'b': board, 'card': card, 'viewer': sc.me('vera'), **{'c%d' % i: c for i, c in enumerate(cols)}}
    for method, path, body, mode in ACTIONS_FOR_MATRIX:
        url = path.format(**sub)
        payload = body
        if isinstance(body, dict):
            payload = {k: (sub[v[1:-1]] if isinstance(v, str) and v.startswith('{') else v) for k, v in body.items()}
        headers = sc.match(card) if mode == 'match' else None
        sc.req(method, url, NOJSON if payload is None else payload, auth=actor, headers=headers)


@scenario
def role_matrix_owner(sc, rng):
    run_matrix(sc, 'olga')


@scenario
def role_matrix_editor(sc, rng):
    run_matrix(sc, 'eddie')


@scenario
def role_matrix_viewer(sc, rng):
    run_matrix(sc, 'vera')


@scenario
def role_matrix_outsider(sc, rng):
    run_matrix(sc, 'otto')


@scenario
def members_management(sc, rng):
    board, cols = setup_board(sc)
    sc.user('nina')
    o, e, v, t = (sc.me(n) for n in ('olga', 'eddie', 'vera', 'otto'))
    r = sc.req
    p = '/boards/%d/members' % board
    r('GET', p, auth='vera', expect=200)
    r('GET', p, auth='otto', expect=404)
    r('POST', p, {}, auth='olga', expect=422)
    r('POST', p, {'username': 'nina'}, auth='olga', expect=422)
    r('POST', p, {'username': 'nina', 'role': 'owner'}, auth='olga', expect=422)
    r('POST', p, {'username': 'nina', 'role': 'admin', 'x': 1}, auth='olga', expect=422)
    r('POST', p, {'username': 5, 'role': 5}, auth='olga', expect=422)
    r('POST', p, {'username': 'ghost', 'role': 'viewer'}, auth='olga', expect=404)
    r('POST', p, {'username': 'olga', 'role': 'viewer'}, auth='olga', expect=409)
    r('POST', p, {'username': 'eddie', 'role': 'viewer'}, auth='olga', expect=409)
    r('POST', p, {'username': 'nina', 'role': 'editor'}, auth='olga', expect=201)
    r('GET', p, auth='nina', expect=200)
    r('PATCH', p + '/%d' % o, {'role': 'viewer'}, auth='olga', expect=409)
    r('PATCH', p + '/%d' % e, {'role': 'owner'}, auth='olga', expect=422)
    r('PATCH', p + '/%d' % e, {}, auth='olga', expect=422)
    r('PATCH', p + '/%d' % e, {'role': 'viewer', 'z': 1}, auth='olga', expect=422)
    r('PATCH', p + '/%d' % t, {'role': 'viewer'}, auth='olga', expect=404)
    r('PATCH', p + '/%d' % e, {'role': 'editor'}, auth='olga', expect=200)
    r('PATCH', p + '/%d' % e, {'role': 'viewer'}, auth='olga', expect=200)
    r('DELETE', p + '/%d' % o, auth='olga', expect=409)
    r('DELETE', p + '/%d' % o, auth='eddie', expect=403)
    r('DELETE', p + '/%d' % v, auth='eddie', expect=403)
    r('DELETE', p + '/%d' % t, auth='eddie', expect=404)
    r('DELETE', p + '/%d' % t, auth='otto', expect=404)
    c = sc.card('nina', board, cols[0], 'assigned', assignee_id=sc.me('nina')).body['id']
    d = sc.card('olga', board, cols[1], 'assigned too', assignee_id=sc.me('nina')).body['id']
    sc.card('olga', board, cols[1], 'other', assignee_id=e)
    r('DELETE', p + '/%d' % sc.me('nina'), auth='nina', expect=204)
    r('GET', p, auth='nina', expect=404)
    r('GET', '/cards/%d' % c, auth='olga', expect=200)
    r('GET', '/cards/%d' % d, auth='olga', expect=200)
    r('GET', '/cards/%d' % c, auth='nina', expect=404)
    r('PATCH', '/cards/%d' % c, {'title': 'stale'}, auth='olga', headers={'If-Match': '"1"'}, expect=412)
    r('DELETE', p + '/%d' % v, auth='olga', expect=204)
    r('DELETE', p + '/%d' % v, auth='olga', expect=404)
    r('POST', p, {'username': 'vera', 'role': 'editor'}, auth='olga', expect=201)
    r('GET', '/boards/%d/activity' % board, auth='olga', expect=200)
    r('GET', '/boards/%d/cards?assignee_id=none' % board, auth='olga', expect=200)


# ------------------------------------------------------------------ columns


@scenario
def columns_ordering_and_names(sc, rng):
    board, _ = setup_board(sc, columns=())
    r = sc.req
    p = '/boards/%d/columns' % board
    a = sc.column('olga', board, 'Backlog')
    b = sc.column('olga', board, 'Review', position=0)
    c = sc.column('olga', board, 'Doing', wip=3, position=1)
    d = sc.column('olga', board, 'Done', position=3)
    e = sc.column('olga', board, 'Archive', position=2)
    r('GET', '/boards/%d' % board, auth='olga', expect=200)
    for body in ({'name': 'backlog'}, {'name': 'BACKLOG', 'wip_limit': 2}, {'name': 'Ü'}):
        r('POST', p, body, auth='olga')
    r('POST', p, {'name': 'STRASSE'}, auth='olga')
    r('POST', p, {'name': 'Straße'}, auth='olga')
    r('POST', p, {'name': 'x', 'position': 99}, auth='olga', expect=422)
    r('POST', p, {'name': 'x', 'position': -1}, auth='olga', expect=422)
    r('POST', p, {'name': 'x', 'position': '1'}, auth='olga', expect=422)
    r('POST', p, {'name': '', 'wip_limit': 0, 'position': 1.0}, auth='olga', expect=422)
    r('POST', p, {'name': 'y' * 31, 'wip_limit': 1001}, auth='olga', expect=422)
    r('POST', p, {'name': 'y' * 30, 'wip_limit': 1000}, auth='olga', expect=201)
    r('POST', p, {'name': 'null limit', 'wip_limit': None}, auth='olga', expect=201)
    r('POST', p, {'name': None}, auth='olga', expect=422)
    r('POST', p, {'wip_limit': 'a', 'name': ['x'], 'position': None}, auth='olga', expect=422)
    r('PATCH', p + '/%d' % a, {'position': 0}, auth='olga', expect=200)
    r('PATCH', p + '/%d' % a, {'position': 99}, auth='olga', expect=422)
    r('PATCH', p + '/%d' % a, {'position': 0, 'name': 'Backlog'}, auth='olga', expect=200)
    r('PATCH', p + '/%d' % a, {'position': 3}, auth='olga', expect=200)
    r('PATCH', p + '/%d' % b, {'name': 'review'}, auth='olga', expect=200)
    r('PATCH', p + '/%d' % b, {'name': 'DONE'}, auth='olga', expect=409)
    r('PATCH', p + '/%d' % b, {'name': 'x', 'wip_limit': None, 'extra': 1}, auth='olga', expect=422)
    r('PATCH', p + '/%d' % c, {'wip_limit': None}, auth='olga', expect=200)
    r('PATCH', p + '/%d' % c, {'wip_limit': 5, 'position': 0, 'name': 'Doing now'}, auth='olga', expect=200)
    r('PATCH', p + '/%d' % c, {'name': None}, auth='olga', expect=422)
    r('PATCH', p + '/%d' % 9999, {'name': 'x'}, auth='olga', expect=404)
    r('PATCH', p + '/%d' % c, {}, auth='olga', expect=200)
    r('DELETE', p + '/%d' % e, auth='olga', expect=204)
    r('DELETE', p + '/%d' % e, auth='olga', expect=404)
    r('GET', '/boards/%d' % board, auth='olga', expect=200)
    other = sc.board('olga', 'Other')
    r('PATCH', '/boards/%d/columns/%d' % (other, d), {'name': 'cross'}, auth='olga', expect=404)
    r('DELETE', '/boards/%d/columns/%d' % (other, d), auth='olga', expect=404)
    r('GET', '/boards/%d/activity' % board, auth='olga', expect=200)


@scenario
def columns_wip_limits(sc, rng):
    board, cols = setup_board(sc, columns=('a', 'b'))
    r = sc.req
    for i in range(3):
        sc.card('olga', board, cols[0], 'card %d' % i)
    p = '/boards/%d/columns/%d' % (board, cols[0])
    r('PATCH', p, {'wip_limit': 2}, auth='olga', expect=409)
    r('PATCH', p, {'wip_limit': 3}, auth='olga', expect=200)
    r('PATCH', p, {'wip_limit': 1, 'name': 'b'}, auth='olga', expect=409)  # duplicate name wins over the limit
    r('PATCH', p, {'wip_limit': 1, 'name': 'renamed'}, auth='olga', expect=409)
    r('PATCH', p, {'wip_limit': 0}, auth='olga', expect=422)
    r('PATCH', p, {'wip_limit': None}, auth='olga', expect=200)
    r('PATCH', p, {'wip_limit': 3}, auth='olga', expect=200)
    r('GET', '/boards/%d' % board, auth='olga', expect=200)
    sc.card('olga', board, cols[0], 'overflow', expect=409)
    sc.card('olga', board, cols[0], '', expect=422)
    sc.card('olga', board, cols[0], 'bad', labels='x', expect=422)  # validation before WIP check
    r('DELETE', p, auth='olga', expect=409)
    r('DELETE', '/boards/%d/columns/%d' % (board, cols[1]), auth='olga', expect=204)
    r('GET', '/boards/%d' % board, auth='olga', expect=200)


# ------------------------------------------------------------------ cards


@scenario
def cards_create_validation(sc, rng):
    board, cols = setup_board(sc)
    sc.user('mia')
    m = sc.me('mia')
    e = sc.me('eddie')
    p = '/boards/%d/columns/%d/cards' % (board, cols[0])
    r = sc.req
    r('POST', p, {}, auth='eddie', expect=422)
    r('POST', p, {'title': None}, auth='eddie', expect=422)
    r('POST', p, {'title': ''}, auth='eddie', expect=422)
    r('POST', p, {'title': 't' * 101}, auth='eddie', expect=422)
    r('POST', p, {'title': '\U0001f600' * 100}, auth='eddie', expect=201)
    r('POST', p, {'title': '\U0001f600' * 101}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'description': 'd' * 1001}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'description': 'd' * 1000}, auth='eddie', expect=201)
    r('POST', p, {'title': 'ok', 'description': None}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'description': 5}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'labels': ['a'] * 2}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'labels': list('abcdef')}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'labels': ['', 'b']}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'labels': ['x' * 21]}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'labels': [1]}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'labels': 'a'}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'labels': None}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'labels': ['A', 'a', 'x' * 20, 'b', 'c']}, auth='eddie', expect=201)
    r('POST', p, {'title': 'ok', 'assignee_id': m}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'assignee_id': '1'}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'assignee_id': True}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'assignee_id': 1.0}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'assignee_id': 9999}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'assignee_id': None}, auth='eddie', expect=201)
    r('POST', p, {'title': 'ok', 'assignee_id': e}, auth='eddie', expect=201)
    for bad in ('2030-02-30', '2030-13-01', '2030-1-1', '20300101', '2030-01-01T00:00:00Z', '2030-00-10', '0000-01-01',
                '2030-04-31', '2023-02-29', ' 2030-01-01', '2030-01-01\n', 5, True, []):
        r('POST', p, {'title': 'ok', 'due_date': bad}, auth='eddie', expect=422)
    for good in ('2030-02-28', '2024-02-29', '1999-12-31', None):
        r('POST', p, {'title': 'ok', 'due_date': good}, auth='eddie', expect=201)
    r('POST', p, {'title': 'ok', 'position': 99}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'position': -1}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'position': None}, auth='eddie', expect=422)
    r('POST', p, {'title': 'ok', 'position': 'x', 'color': 'red', 'id': 3, 'version': 1}, auth='eddie', expect=422)
    r('POST', p, {'title': 5, 'description': 5, 'labels': 5, 'assignee_id': 'a', 'due_date': 5, 'position': 'a',
                  'zeta': 1, 'alpha': 2}, auth='eddie', expect=422)
    r('POST', p, {'description': 5, 'labels': [1, 1], 'assignee_id': 9999, 'due_date': 'no', 'position': 99}, auth='eddie',
      expect=422)
    r('POST', '/boards/%d/columns/%d/cards' % (board, 9999), {'title': 'x'}, auth='eddie', expect=404)
    r('POST', p, raw='{"title": "x",}', auth='eddie', expect=400)
    r('POST', p, raw='null', auth='eddie', expect=400)
    r('POST', p, raw='"title"', auth='eddie', expect=400)
    r('POST', p, raw='\xff\xfe'.encode('latin-1').decode('latin-1'), auth='eddie')
    r('GET', '/boards/%d' % board, auth='olga', expect=200)


@scenario
def cards_ordering_and_move(sc, rng):
    board, cols = setup_board(sc)
    a, b, c = cols
    r = sc.req
    ids = {}
    for index in range(5):
        ids[index] = sc.card('eddie', board, a, 'a%d' % index).body['id']
    sc.card('eddie', board, a, 'front', position=0)
    sc.card('eddie', board, a, 'middle', position=3)
    sc.card('eddie', board, a, 'end', position=7)
    for index in range(3):
        sc.card('eddie', board, b, 'b%d' % index)
    r('GET', '/boards/%d' % board, auth='vera', expect=200)

    def move(card, column, position=None, expect=200, who='eddie', headers=None):
        body = {'column_id': column}
        if position is not None:
            body['position'] = position
        return r('POST', '/cards/%d/move' % card, body, auth=who, headers=headers or sc.match(card), expect=expect)

    move(ids[0], a, 4)
    move(ids[1], a, 0)
    move(ids[4], a)
    move(ids[4], a, 99, expect=422)
    move(ids[4], a, 7, expect=200)
    move(ids[4], a, 8, expect=422)
    move(ids[3], b, 1)
    move(ids[3], b, 5, expect=422)
    move(ids[2], b, 4)
    move(ids[2], c)
    move(ids[2], c, 0, expect=200)
    move(ids[2], c, 0, expect=200)
    move(ids[1], c, 1, expect=200)
    move(ids[1], c, -1, expect=422)
    move(ids[1], c, '1', expect=422)
    r('GET', '/boards/%d' % board, auth='vera', expect=200)
    r('GET', '/cards/%d' % ids[0], auth='vera', expect=200)
    move(ids[0], 9999, expect=422)
    move(ids[0], 'x', expect=422)
    move(ids[0], None, expect=422)
    move(ids[0], a, expect=200)
    r('POST', '/cards/%d/move' % ids[0], {}, auth='eddie', headers=sc.match(ids[0]), expect=422)
    r('POST', '/cards/%d/move' % ids[0], {'column_id': a, 'position': 0, 'extra': 1}, auth='eddie',
      headers=sc.match(ids[0]), expect=422)
    r('POST', '/cards/%d/move' % ids[0], {'column_id': 9999, 'position': 99}, auth='eddie', headers=sc.match(ids[0]),
      expect=422)
    r('POST', '/cards/%d/move' % ids[0], {'column_id': 'x', 'position': -4}, auth='eddie', headers=sc.match(ids[0]),
      expect=422)
    other = sc.board('olga', 'other board')
    oc = sc.column('olga', other, 'foreign')
    move(ids[0], oc, expect=422)
    r('DELETE', '/cards/%d' % ids[1], auth='eddie', headers=sc.match(ids[1]), expect=204)
    r('DELETE', '/cards/%d' % ids[0], auth='eddie', headers=sc.match(ids[0]), expect=204)
    r('GET', '/boards/%d' % board, auth='vera', expect=200)
    r('GET', '/boards/%d/activity?limit=100' % board, auth='vera', expect=200)


@scenario
def cards_wip_enforcement(sc, rng):
    board, cols = setup_board(sc, columns=())
    full = sc.column('olga', board, 'full', wip=2)
    free = sc.column('olga', board, 'free')
    one = sc.card('eddie', board, full, 'one').body['id']
    two = sc.card('eddie', board, full, 'two').body['id']
    r = sc.req
    sc.card('eddie', board, full, 'three', expect=409)
    sc.card('eddie', board, full, 'three', position=0, expect=409)
    sc.card('eddie', board, full, 'three', position=9, expect=422)
    loose = sc.card('eddie', board, free, 'loose').body['id']
    r('POST', '/cards/%d/move' % loose, {'column_id': full}, auth='eddie', headers=sc.match(loose), expect=409)
    r('POST', '/cards/%d/move' % loose, {'column_id': full, 'position': 0}, auth='eddie', headers=sc.match(loose),
      expect=409)
    r('POST', '/cards/%d/move' % one, {'column_id': full, 'position': 1}, auth='eddie', headers=sc.match(one), expect=200)
    r('POST', '/cards/%d/move' % one, {'column_id': full}, auth='eddie', headers=sc.match(one), expect=200)
    r('POST', '/cards/%d/move' % one, {'column_id': free}, auth='eddie', headers=sc.match(one), expect=200)
    r('POST', '/cards/%d/move' % loose, {'column_id': full}, auth='eddie', headers=sc.match(loose), expect=200)
    r('POST', '/cards/%d/move' % one, {'column_id': full}, auth='eddie', headers=sc.match(one), expect=409)
    r('DELETE', '/cards/%d' % two, auth='eddie', headers=sc.match(two), expect=204)
    r('POST', '/cards/%d/move' % one, {'column_id': full}, auth='eddie', headers=sc.match(one), expect=200)
    r('PATCH', '/boards/%d/columns/%d' % (board, full), {'wip_limit': 5}, auth='olga', expect=200)
    sc.card('eddie', board, full, 'three', expect=201)
    sc.card('eddie', board, full, 'four', expect=201)
    sc.card('eddie', board, full, 'five', expect=201)
    sc.card('eddie', board, full, 'six', expect=409)
    r('GET', '/boards/%d' % board, auth='eddie', expect=200)


@scenario
def etag_if_match_rules(sc, rng):
    board, cols = setup_board(sc)
    card = sc.card('eddie', board, cols[0], 'subject', description='first').body['id']
    r = sc.req
    p = '/cards/%d' % card
    r('GET', p, auth='vera', expect=200)
    r('PATCH', p, {'title': 'x'}, auth='eddie', expect=428)
    r('DELETE', p, auth='eddie', expect=428)
    r('POST', p + '/move', {'column_id': cols[1]}, auth='eddie', expect=428)
    r('PATCH', p, {'title': 'x'}, auth='vera', expect=403)  # role before precondition
    r('PATCH', p, {'title': 'x'}, auth='otto', expect=404)
    r('PATCH', p, raw='not json', auth='eddie', expect=428)  # precondition before body
    r('PATCH', p, raw='not json', auth='eddie', headers={'If-Match': '"9"'}, expect=412)
    r('PATCH', p, {'title': ''}, auth='eddie', headers={'If-Match': '"9"'}, expect=412)
    r('PATCH', p, raw='not json', auth='eddie', headers={'If-Match': '"1"'}, expect=400)
    r('PATCH', p, {'title': ''}, auth='eddie', headers={'If-Match': '"1"'}, expect=422)
    for value in ('1', 'W/"1"', '"1', '""', '"01"', '"2"', '"0"', ' ', 'abc', '"1""1"', "'1'", '"1" "1"', '*x', 'w/"1"'):
        r('PATCH', p, {'title': 'x'}, auth='eddie', headers={'If-Match': value}, expect=412)
    r('PATCH', p, {'title': 'new'}, auth='eddie', headers={'If-Match': '"1"'}, expect=200)
    r('PATCH', p, {'title': 'again'}, auth='eddie', headers={'If-Match': '"1"'}, expect=412)
    r('PATCH', p, {'title': 'again'}, auth='eddie', headers={'If-Match': '"2"'}, expect=200)
    r('PATCH', p, {'title': 'again'}, auth='eddie', headers={'If-Match': '"3"'}, expect=200)  # no change, no new version
    r('PATCH', p, {'title': 'again', 'description': 'first'}, auth='eddie', headers={'If-Match': '"3"'}, expect=200)
    r('PATCH', p, {}, auth='eddie', headers={'If-Match': '"3"'}, expect=200)
    r('PATCH', p, {'labels': ['x']}, auth='eddie', headers={'If-Match': '*'}, expect=200)
    r('PATCH', p, {'labels': ['x']}, auth='eddie', headers={'If-Match': '"4"'}, expect=200)
    r('PATCH', p, {'due_date': '2031-01-01'}, auth='eddie', headers={'If-Match': '"9", "4"'}, expect=200)
    r('PATCH', p, {'due_date': '2031-01-02'}, auth='eddie', headers={'If-Match': '"4","5"'}, expect=200)
    r('PATCH', p, {'due_date': '2031-01-03'}, auth='eddie', headers={'If-Match': ' "1" ,  "6"  '}, expect=200)
    r('PATCH', p, {'due_date': None}, auth='eddie', headers={'If-Match': '"7"'}, expect=200)
    r('PATCH', p, {'due_date': None}, auth='eddie', headers={'If-Match': '"8"'}, expect=200)
    r('POST', p + '/move', {'column_id': cols[1]}, auth='eddie', headers={'If-Match': '"8"'}, expect=200)
    r('POST', p + '/move', {'column_id': cols[1]}, auth='eddie', headers={'If-Match': '"9"'}, expect=200)
    r('POST', p + '/move', {'column_id': cols[1]}, auth='eddie', headers={'If-Match': '"9"'}, expect=200)
    r('POST', p + '/move', {'column_id': cols[0]}, auth='eddie', headers={'If-Match': '"8"'}, expect=412)
    r('POST', p + '/move', {'column_id': 9999}, auth='eddie', headers={'If-Match': '"8"'}, expect=412)
    r('DELETE', p, auth='eddie', headers={'If-Match': '"8"'}, expect=412)
    r('DELETE', p, auth='eddie', headers={'If-Match': '"9"'}, expect=204)
    r('DELETE', p, auth='eddie', headers={'If-Match': '"9"'}, expect=404)
    r('PATCH', p, {'title': 'x'}, auth='eddie', headers={'If-Match': '"9"'}, expect=404)
    r('GET', p, auth='eddie', expect=404)


@scenario
def conditional_get(sc, rng):
    board, cols = setup_board(sc)
    card = sc.card('eddie', board, cols[0], 'subject').body['id']
    p = '/cards/%d' % card
    r = sc.req
    for value in ('"1"', '*', '"2", "1"', '"2"', 'W/"1"', '1', '', '"1" '):
        r('GET', p, auth='vera', headers={'If-None-Match': value}, expect=None)
    r('PATCH', p, {'title': 'changed'}, auth='eddie', headers=sc.match(card), expect=200)
    for value in ('"1"', '"2"', '*'):
        r('GET', p, auth='vera', headers={'If-None-Match': value})
    r('GET', p, auth='otto', headers={'If-None-Match': '"2"'}, expect=404)
    r('GET', p, headers={'If-None-Match': '"2"'}, expect=401)
    r('GET', p, auth='vera', headers={'If-Match': '"9"'}, expect=200)
    r('GET', '/cards/%d' % 9999, auth='vera', headers={'If-None-Match': '*'}, expect=404)


@scenario
def card_patch_fields(sc, rng):
    board, cols = setup_board(sc)
    sc.user('nell')
    sc.member('olga', board, 'nell', 'viewer')
    n = sc.me('nell')
    card = sc.card('eddie', board, cols[0], 'subject', labels=['a', 'b'], due_date='2031-05-05').body['id']
    p = '/cards/%d' % card
    r = sc.req

    def patch(body, expect=None, who='eddie'):
        return r('PATCH', p, body, auth=who, headers=sc.match(card), expect=expect)

    patch({'title': 'T2'}, 200)
    patch({'description': 'd'}, 200)
    patch({'labels': ['b', 'a']}, 200)
    patch({'labels': ['b', 'a']}, 200)
    patch({'labels': []}, 200)
    patch({'assignee_id': n}, 200)
    patch({'assignee_id': None}, 200)
    patch({'assignee_id': 0}, 422)
    patch({'assignee_id': 9999}, 422)
    patch({'due_date': None, 'description': ''}, 200)
    patch({'due_date': '2031-06-31'}, 422)
    patch({'title': None}, 422)
    patch({'description': None}, 422)
    patch({'labels': None}, 422)
    patch({'position': 1}, 422)
    patch({'column_id': cols[1]}, 422)
    patch({'id': 5, 'version': 3, 'created_by': 1, 'board_id': 1}, 422)
    patch({'title': 'T3', 'description': 'D3', 'labels': ['z'], 'assignee_id': n, 'due_date': '2032-01-01'}, 200)
    patch({'title': 'T3', 'description': 'D3', 'labels': ['z'], 'assignee_id': n, 'due_date': '2032-01-01'}, 200)
    patch({'title': 'T4', 'zzz': 1, 'aaa': 2, 'labels': 'x', 'due_date': 'bad'}, 422)
    patch({'title': 'x'}, 403, who='nell')
    r('GET', p, auth='nell', expect=200)
    r('GET', '/boards/%d/activity' % board, auth='nell', expect=200)
    r('GET', '/boards/%d/activity?card_id=%d' % (board, card), auth='nell', expect=200)


@scenario
def cards_list_filters(sc, rng):
    board, cols = setup_board(sc)
    sc.user('gus')
    sc.member('olga', board, 'gus', 'editor')
    users = [sc.me('eddie'), sc.me('gus'), None]
    titles = ['Fix login bug', 'fix LOGIN page', 'Write docs', 'Ship Über release', 'Straáe', 'STRASSE plan',
              'café menu', 'CAFÉ order', '100% done', 'a_b', 'aXb', 'it\'s "quoted"']
    for index, title in enumerate(titles):
        labels = rng.sample(['bug', 'ui', 'Bug', 'api'], rng.randint(0, 3))
        card = sc.card('eddie', board, cols[index % 3], title, assignee_id=users[index % 3],
                       description=rng.choice(['', 'login flow', 'DOCS here', 'straße', '%_']),
                       labels=labels)
    r = sc.req
    base = '/boards/%d/cards' % board
    queries = ['', '?q=login', '?q=LOGIN', '?q=docs', '?q=%C3%9Cber', '?q=%C3%BCBER', '?q=stra%C3%9Fe', '?q=strasse', '?q=caf%C3%A9',
               '?q=%25', '?q=_', '?q=a_b', '?q=%22quoted', "?q=it's", '?q=+', '?q=', '?q=nomatch',
               '?column_id=%d' % cols[0], '?column_id=%d&q=fix' % cols[0], '?column_id=9999', '?column_id=x',
               '?assignee_id=none', '?assignee_id=%d' % users[0], '?assignee_id=%d' % users[1], '?assignee_id=9999',
               '?assignee_id=None', '?assignee_id=x', '?label=bug', '?label=Bug', '?label=BUG', '?label=', '?label=api&q=a',
               '?label=bug&assignee_id=none', '?limit=3', '?limit=3&label=ui', '?limit=2&q=fix', '?limit=1000',
               '?limit=x&column_id=y&assignee_id=z', '?limit=0&assignee_id=q', '?q=a%20b', '?q=login%20bug']
    for query in queries:
        r('GET', base + query, auth='vera')
    cursor = None
    for _ in range(10):
        response = r('GET', base + '?limit=5&label=ui' + ('&cursor=' + cursor if cursor else ''), auth='olga', expect=200)
        cursor = response.body['next_cursor']
        if not cursor:
            break
    r('GET', base, auth='otto', expect=404)


@scenario
def cards_pagination_exact_cursors(sc, rng):
    board, cols = setup_board(sc, columns=('only',))
    cards = [sc.card('eddie', board, cols[0], 'card %d' % i).body['id'] for i in range(26)]
    r = sc.req
    base = '/boards/%d/cards' % board
    r('GET', base, auth='vera', expect=200)
    r('GET', base + '?limit=26', auth='vera', expect=200)
    r('GET', base + '?limit=25', auth='vera', expect=200)
    r('GET', base + '?limit=1', auth='vera', expect=200)
    r('GET', base + '?limit=100', auth='vera', expect=200)
    r('GET', base + '?cursor=c%d&limit=100' % cards[-1], auth='vera', expect=200)
    r('GET', base + '?cursor=c%d&limit=100' % cards[-2], auth='vera', expect=200)
    r('GET', base + '?cursor=c%d&limit=1' % cards[-2], auth='vera', expect=200)
    r('GET', base + '?cursor=c%d&limit=1' % cards[-3], auth='vera', expect=200)
    r('GET', base + '?cursor=c0&limit=2', auth='vera', expect=200)
    r('GET', base + '?cursor=c%d' % (cards[3] + 1000), auth='vera', expect=200)
    page = r('GET', base + '?limit=10', auth='vera', expect=200).body
    sc.req('DELETE', '/cards/%d' % cards[9], auth='eddie', headers=sc.match(cards[9]), expect=204)
    sc.req('DELETE', '/cards/%d' % cards[12], auth='eddie', headers=sc.match(cards[12]), expect=204)
    new = sc.card('eddie', board, cols[0], 'late', position=0).body['id']
    page2 = r('GET', base + '?limit=10&cursor=' + page['next_cursor'], auth='vera', expect=200).body
    r('GET', base + '?limit=10&cursor=' + page2['next_cursor'], auth='vera', expect=200)
    r('GET', base + '?limit=10&cursor=c%d' % new, auth='vera', expect=200)
    r('GET', base + '?cursor=bad', auth='vera', expect=400)
    r('GET', base + '?cursor=bad&limit=0', auth='vera', expect=400)
    r('GET', base + '?cursor=bad', auth='otto', expect=404)


@scenario
def activity_feed(sc, rng):
    board, cols = setup_board(sc, columns=())
    other = sc.board('olga', 'second board')
    sc.req('PATCH', '/boards/%d' % board, {'name': 'Renamed project'}, auth='olga', expect=200)
    a = sc.column('olga', board, 'A')
    b = sc.column('olga', board, 'B', wip=4)
    sc.column('olga', other, 'O1')
    c1 = sc.card('eddie', board, a, 'first', assignee_id=sc.me('eddie')).body['id']
    c2 = sc.card('eddie', board, a, 'second').body['id']
    sc.card('olga', other, sc.model.boards[other]['columns'][0], 'foreign')
    r = sc.req
    r('PATCH', '/cards/%d' % c1, {'title': 'first!', 'labels': ['x'], 'due_date': '2030-12-12'}, auth='eddie',
      headers=sc.match(c1), expect=200)
    r('PATCH', '/cards/%d' % c1, {'title': 'first!'}, auth='eddie', headers=sc.match(c1), expect=200)
    r('POST', '/cards/%d/move' % c1, {'column_id': b, 'position': 0}, auth='eddie', headers=sc.match(c1), expect=200)
    r('POST', '/cards/%d/move' % c2, {'column_id': a, 'position': 0}, auth='eddie', headers=sc.match(c2), expect=200)
    r('POST', '/cards/%d/move' % c2, {'column_id': a, 'position': 0}, auth='eddie', headers=sc.match(c2), expect=200)
    r('PATCH', '/boards/%d/columns/%d' % (board, a), {'name': 'A2', 'wip_limit': 9, 'position': 1}, auth='olga', expect=200)
    r('PATCH', '/boards/%d/members/%d' % (board, sc.me('vera')), {'role': 'editor'}, auth='olga', expect=200)
    r('PATCH', '/boards/%d/members/%d' % (board, sc.me('vera')), {'role': 'editor'}, auth='olga', expect=200)
    r('DELETE', '/cards/%d' % c2, auth='eddie', headers=sc.match(c2), expect=204)
    r('DELETE', '/boards/%d/members/%d' % (board, sc.me('vera')), auth='olga', expect=204)
    r('DELETE', '/boards/%d/columns/%d' % (board, b), auth='olga', expect=409)
    extra = sc.column('olga', board, 'tmp')
    r('DELETE', '/boards/%d/columns/%d' % (board, extra), auth='olga', expect=204)
    base = '/boards/%d/activity' % board
    r('GET', base, auth='eddie', expect=200)
    r('GET', base + '?limit=100', auth='eddie', expect=200)
    for query in ('?limit=3', '?limit=1', '?action=card_moved', '?action=card_updated&limit=1', '?card_id=%d' % c1,
                  '?card_id=%d&action=card_moved' % c1, '?card_id=%d' % c2, '?card_id=0', '?action=member_removed',
                  '?action=nope', '?action=', '?card_id=x', '?limit=0&action=nope&card_id=x', '?action=Card_Moved'):
        r('GET', base + query, auth='eddie')
    cursor = None
    for _ in range(12):
        response = r('GET', base + '?limit=4' + ('&cursor=' + cursor if cursor else ''), auth='eddie', expect=200)
        cursor = response.body['next_cursor']
        if not cursor:
            break
    r('GET', base + '?limit=4&cursor=c%d' % sc.model.activity[-1]['id'], auth='eddie', expect=200)
    r('GET', base, auth='vera', expect=404)
    r('GET', base + '?cursor=zz', auth='otto', expect=404)
    r('GET', '/boards/%d/activity' % other, auth='olga', expect=200)


@scenario
def ids_are_never_reused(sc, rng):
    board, cols = setup_board(sc, columns=('a',))
    card = sc.card('eddie', board, cols[0], 'one').body['id']
    r = sc.req
    r('DELETE', '/cards/%d' % card, auth='eddie', headers=sc.match(card), expect=204)
    again = sc.card('eddie', board, cols[0], 'two').body['id']
    assert again == card + 1
    extra = sc.column('olga', board, 'tmp')
    r('DELETE', '/boards/%d/columns/%d' % (board, extra), auth='olga', expect=204)
    sc.column('olga', board, 'new')
    other = sc.board('olga', 'temp board')
    r('DELETE', '/boards/%d' % other, auth='olga', expect=204)
    sc.restart('kill')
    sc.login('olga')
    sc.board('olga', 'after restart')
    sc.login('eddie')
    sc.card('eddie', board, cols[0], 'three')
    r('GET', '/boards/%d' % board, auth='olga', expect=200)
    r('GET', '/boards/%d/activity' % board, auth='olga', expect=200)
    r('POST', '/register', {'username': 'zed_new', 'password': 'a-password'}, expect=201)
    r('DELETE', '/boards/%d' % board, auth='olga', expect=204)
    sc.restart('term')
    sc.board('olga', 'last')
    r('GET', '/boards', auth='olga', expect=200)
    sc.login('olga')
    r('GET', '/boards', auth='olga', expect=200)


@scenario
def password_not_stored_in_plain_text(sc, rng):
    secrets = []
    for index in range(3):
        password = 'Correct-Horse-%d-%d' % (index, rng.randint(10 ** 5, 10 ** 6))
        secrets.append(password)
        sc.user('secret%d' % index, password)
    sc.board('secret0', 'b')
    sc.req('POST', '/login', {'username': 'secret1', 'password': 'wrong-' + secrets[1]}, expect=401)
    sc.scan(secrets)
    sc.restart('term')
    sc.login('secret1')
    sc.scan(secrets)


@scenario
def persistence_full_state(sc, rng):
    board, cols = setup_board(sc)
    cards = []
    for index in range(9):
        cards.append(sc.card('eddie', board, cols[index % 3], 'persist %d' % index, labels=['l%d' % index],
                             assignee_id=sc.me('eddie') if index % 2 else None).body['id'])
    sc.req('PATCH', '/boards/%d/columns/%d' % (board, cols[1]), {'wip_limit': 3, 'position': 0}, auth='olga', expect=200)
    sc.req('POST', '/cards/%d/move' % cards[0], {'column_id': cols[2], 'position': 1}, auth='eddie',
           headers=sc.match(cards[0]), expect=200)
    sc.req('PATCH', '/cards/%d' % cards[1], {'title': 'edited'}, auth='eddie', headers=sc.match(cards[1]), expect=200)
    stale = sc.version(cards[1])
    probes = lambda: [  # noqa: E731
        sc.req('GET', '/boards/%d' % board, auth='vera', expect=200),
        sc.req('GET', '/boards/%d/activity?limit=100' % board, auth='vera', expect=200),
        sc.req('GET', '/boards/%d/members' % board, auth='vera', expect=200),
        sc.req('GET', '/boards', auth='vera', expect=200),
        sc.req('GET', '/cards/%d' % cards[1], auth='vera', expect=200)]
    probes()
    sc.restart('term')
    probes()
    sc.req('PATCH', '/cards/%d' % cards[1], {'title': 'edited'}, auth='eddie', headers={'If-Match': '"%d"' % (stale - 1)},
           expect=412)
    sc.req('PATCH', '/cards/%d' % cards[1], {'title': 'after restart'}, auth='eddie', headers={'If-Match': '"%d"' % stale},
           expect=200)
    sc.req('POST', '/cards/%d/move' % cards[2], {'column_id': cols[1], 'position': 0}, auth='eddie',
           headers=sc.match(cards[2]), expect=409 if sc.model.columns[cols[1]]['wip_limit'] and
           len(sc.model.columns[cols[1]]['cards']) >= 3 else 200)
    sc.restart('kill')
    probes()
    sc.restart('kill')
    sc.restart('term')
    sc.login('vera')
    probes()
    sc.login('olga')
    issued = sc.t
    sc.req('GET', '/me', auth='olga', at=issued + 3590, expect=200)
    sc.restart('kill')
    sc.req('GET', '/me', auth='olga', at=issued + 3599, expect=200)
    sc.req('GET', '/me', auth='olga', at=issued + 3600, expect=401)
    sc.restart('term')
    sc.req('GET', '/me', auth='olga', at=issued + 3700, expect=401)


@scenario
def cross_board_isolation(sc, rng):
    for name in ('uma', 'vic'):
        sc.user(name)
    b1, b2 = sc.board('uma', 'one'), sc.board('vic', 'two')
    sc.member('uma', b1, 'vic', 'viewer')
    c1, c2 = sc.column('uma', b1, 'x'), sc.column('vic', b2, 'y')
    card1 = sc.card('uma', b1, c1, 'u').body['id']
    card2 = sc.card('vic', b2, c2, 'v').body['id']
    r = sc.req
    r('GET', '/cards/%d' % card1, auth='vic', expect=200)
    r('GET', '/cards/%d' % card2, auth='uma', expect=404)
    r('PATCH', '/cards/%d' % card2, {'title': 'hack'}, auth='uma', headers=sc.match(card2), expect=404)
    r('POST', '/boards/%d/columns/%d/cards' % (b1, c2), {'title': 'x'}, auth='uma', expect=404)
    r('POST', '/boards/%d/columns/%d/cards' % (b2, c2), {'title': 'x'}, auth='uma', expect=404)
    r('POST', '/boards/%d/columns/%d/cards' % (b1, c1), {'title': 'x', 'assignee_id': sc.me('vic')}, auth='uma', expect=201)
    r('POST', '/boards/%d/columns/%d/cards' % (b2, c2), {'title': 'x', 'assignee_id': sc.me('uma')}, auth='vic', expect=422)
    r('POST', '/cards/%d/move' % card1, {'column_id': c2}, auth='uma', headers=sc.match(card1), expect=422)
    r('DELETE', '/boards/%d/columns/%d' % (b1, c2), auth='uma', expect=404)
    r('GET', '/boards/%d/cards?column_id=%d' % (b1, c2), auth='uma', expect=200)
    r('GET', '/boards/%d/activity?card_id=%d' % (b1, card2), auth='uma', expect=200)
    r('DELETE', '/boards/%d' % b1, auth='uma', expect=204)
    r('GET', '/cards/%d' % card1, auth='vic', expect=404)
    r('GET', '/cards/%d' % card2, auth='vic', expect=200)
    r('GET', '/boards/%d/activity' % b2, auth='vic', expect=200)


@scenario
def two_clients_lost_update(sc, rng):
    board, cols = setup_board(sc)
    card = sc.card('olga', board, cols[0], 'shared', description='v1').body['id']
    r = sc.req
    p = '/cards/%d' % card
    e1 = r('GET', p, auth='olga', expect=200).headers['ETag']
    e2 = r('GET', p, auth='eddie', expect=200).headers['ETag']
    r('PATCH', p, {'description': 'olga was here'}, auth='olga', headers={'If-Match': e1}, expect=200)
    r('PATCH', p, {'description': 'eddie was here'}, auth='eddie', headers={'If-Match': e2}, expect=412)
    fresh = r('GET', p, auth='eddie', expect=200).headers['ETag']
    r('PATCH', p, {'description': 'eddie merged'}, auth='eddie', headers={'If-Match': fresh}, expect=200)
    r('POST', p + '/move', {'column_id': cols[2]}, auth='olga', headers={'If-Match': fresh}, expect=412)
    fresh = r('GET', p, auth='olga', expect=200).headers['ETag']
    r('POST', p + '/move', {'column_id': cols[2]}, auth='olga', headers={'If-Match': fresh}, expect=200)
    r('DELETE', p, auth='eddie', headers={'If-Match': fresh}, expect=412)
    r('DELETE', p, auth='eddie', headers={'If-Match': '*'}, expect=204)


@scenario
def unicode_and_exact_lengths(sc, rng):
    board, cols = setup_board(sc, columns=('été', '日本'))
    r = sc.req
    r('POST', '/boards/%d/columns' % board, {'name': 'ÉTÉ'}, auth='olga', expect=409)
    r('POST', '/boards/%d/columns' % board, {'name': '日本'}, auth='olga', expect=409)
    r('POST', '/boards/%d/columns' % board, {'name': 'été'}, auth='olga', expect=201)
    for word in UNICODE_WORDS:
        sc.card('eddie', board, cols[0], word, description=word.swapcase())
    sc.card('eddie', board, cols[0], 'x' * 100, description='y' * 1000)
    r('PATCH', '/boards/%d' % board, {'name': '日' * 50}, auth='olga', expect=200)
    r('PATCH', '/boards/%d' % board, {'name': '日' * 51}, auth='olga', expect=422)
    for q in ('stra', 'STRASSE', 'strasse', 'sTRAsse', '%C3%A9cole', '%C3%89COLE', 'NA%C3%8FVE', '%E6%97%A5', 'istanbul',
              'i%CC%87stanbul', '%CF%83%CE%AF%CF%83%CF%85', '%F0%9F%98%80', 'SMILE', '%CE%A3%CE%8A%CE%A3'):
        r('GET', '/boards/%d/cards?q=%s' % (board, q), auth='vera', expect=200)
    r('GET', '/boards/%d' % board, auth='vera', expect=200)


# ------------------------------------------------------------------ random walks (model-guided)


class Walker:
    """Generates a long random sequence of valid and invalid operations guided by the model's state."""

    def __init__(self, sc, rng, restarts=False, users=4):
        self.sc, self.rng, self.restarts = sc, rng, restarts
        self.names = ['wu%d' % i for i in range(users)]
        for name in self.names:
            sc.user(name)
        self.ids = {name: sc.me(name) for name in self.names}

    def pick_board(self, user):
        boards = [b for b in self.sc.model.boards.values() if self.ids[user] in b['members']]
        return self.rng.choice(boards) if boards else None

    def maybe_stale(self, card_id):
        sc, rng = self.sc, self.rng
        roll = rng.random()
        if roll < 0.72:
            return sc.match(card_id)
        if roll < 0.82:
            return {'If-Match': '"%d"' % max(0, sc.version(card_id) - rng.randint(1, 2))}
        if roll < 0.87:
            return {'If-Match': '*'}
        if roll < 0.92:
            return {'If-Match': '"%d", "%d"' % (sc.version(card_id) + 5, sc.version(card_id))}
        return {}

    def bad_value(self):
        return self.rng.choice(BAD_VALUES)

    def title(self):
        rng = self.rng
        return rng.choice(WORDS + UNICODE_WORDS) + ' ' + rng.choice(WORDS)

    def card_body(self, board, partial):
        rng = self.rng
        body = {}
        if not partial or rng.random() < 0.5:
            body['title'] = self.title()
        if rng.random() < 0.4:
            body['description'] = rng.choice(['', 'some text', 'Note about ' + rng.choice(WORDS), 'x' * rng.randint(0, 30)])
        if rng.random() < 0.4:
            body['labels'] = rng.sample(['bug', 'ui', 'api', 'ops', 'doc', 'Bug'], rng.randint(0, 4))
        if rng.random() < 0.4:
            members = sorted(board['members'])
            body['assignee_id'] = rng.choice(members + [None])
        if rng.random() < 0.3:
            body['due_date'] = rng.choice([None, '2031-%02d-%02d' % (rng.randint(1, 12), rng.randint(1, 28))])
        if rng.random() < 0.1 and body:
            body[rng.choice(list(body))] = self.bad_value()
        if rng.random() < 0.04:
            body[rng.choice(['color', 'id', 'version', 'column_id'])] = rng.randint(0, 5)
        return body

    def step(self):
        sc, rng = self.sc, self.rng
        op = rng.choices(['board', 'member', 'column', 'column_patch', 'column_delete', 'card', 'patch', 'move', 'delete',
                          'read', 'list', 'activity', 'misc', 'board_patch', 'member_patch'],
                         [2, 2, 4, 3, 1, 14, 10, 14, 4, 4, 6, 4, 3, 1, 2])[0]
        boards = list(sc.model.boards.values())
        board = rng.choice(boards) if boards else None
        if board is None and op != 'misc':
            op = 'board'
        if board is not None:
            owner_ops = {'member', 'column', 'column_patch', 'column_delete', 'board_patch', 'member_patch'}
            writer_ops = {'card', 'patch', 'move', 'delete'}
            by_id = {v: k for k, v in self.ids.items()}
            members = [by_id[u] for u in sorted(board['members']) if u in by_id]
            if rng.random() < 0.88 and members:
                if op in owner_ops:
                    members = [by_id[board['owner_id']]]
                elif op in writer_ops:
                    members = [by_id[u] for u, role in sorted(board['members'].items()) if role != 'viewer'] or members
                user = rng.choice(members)
            else:
                user = rng.choice(self.names)
        else:
            user = rng.choice(self.names)
        if sc.model.tokens and rng.random() < 0.01:
            sc.t += rng.randint(1000, 4000)  # let some tokens expire
            sc.req('GET', '/me', auth=user)
        record = sc.model.tokens.get(sc.tokens.get(user))
        if rng.random() < 0.02 or record is None or record['expires'] <= sc.t + 30:
            sc.login(user)
        if board is not None and user not in self.ids:
            pass
        board = board if board is not None and self.ids[user] in board['members'] else None if rng.random() < 0.5 else board
        cols = list(board['columns']) if board else []
        cards = [c for c in sc.model.cards.values() if board and c['board_id'] == board['id']]
        bid = board['id'] if board else 0
        if rng.random() < 0.03:
            bid = rng.choice([0, 9999, rng.randint(1, 5)])
        r = sc.req
        if op == 'board':
            if rng.random() < 0.7:
                sc.board(user, self.title()[:50])
            else:
                r('POST', '/boards', {'name': rng.choice(['', 5, 'x' * 51])}, auth=user)
        elif op == 'member':
            target = rng.choice(self.names + ['ghost'])
            r('POST', '/boards/%d/members' % bid, {'username': target, 'role': rng.choice(['editor', 'viewer', 'viewer', 'bad'])},
              auth=user)
        elif op == 'member_patch' and board:
            target = rng.choice(list(board['members']))
            if rng.random() < 0.5:
                r('PATCH', '/boards/%d/members/%d' % (bid, target), {'role': rng.choice(['editor', 'viewer'])}, auth=user)
            elif rng.random() < 0.5:
                r('DELETE', '/boards/%d/members/%d' % (bid, target), auth=user)
            else:
                r('DELETE', '/boards/%d/members/%d' % (bid, self.ids[user]), auth=user)
        elif op == 'column':
            body = {'name': rng.choice(['todo', 'doing', 'done', 'review', 'Todo', 'blocked', 'qa', 'ideas']) +
                    rng.choice(['', '', '2'])}
            if rng.random() < 0.4:
                body['wip_limit'] = rng.choice([None, 1, 2, 3, 5])
            if rng.random() < 0.4:
                body['position'] = rng.randint(0, len(cols) + (1 if rng.random() < 0.1 else 0))
            if rng.random() < 0.05:
                body[rng.choice(list(body))] = self.bad_value()
            r('POST', '/boards/%d/columns' % bid, body, auth=user)
        elif op == 'column_patch' and cols:
            body = {}
            if rng.random() < 0.4:
                body['name'] = rng.choice(['todo', 'doing', 'done', 'review', 'x', 'Todo']) + str(rng.randint(0, 3))
            if rng.random() < 0.5:
                body['wip_limit'] = rng.choice([None, 1, 2, 3, 4, 6])
            if rng.random() < 0.5:
                body['position'] = rng.randint(0, len(cols))
            if rng.random() < 0.05:
                body['zzz'] = 1
            r('PATCH', '/boards/%d/columns/%d' % (bid, rng.choice(cols + [9999])), body, auth=user)
        elif op == 'column_delete' and cols:
            r('DELETE', '/boards/%d/columns/%d' % (bid, rng.choice(cols)), auth=user)
        elif op == 'card' and cols:
            body = self.card_body(board, False)
            if rng.random() < 0.5:
                body['position'] = rng.randint(0, 8)
            if rng.random() < 0.03:
                r('POST', '/boards/%d/columns/%d/cards' % (bid, rng.choice(cols)), raw=rng.choice(['{"title": ', '[]', 'null', '']),
                  auth=user)
            else:
                r('POST', '/boards/%d/columns/%d/cards' % (bid, rng.choice(cols)), body, auth=user)
        elif op == 'patch' and cards:
            card = rng.choice(cards)
            r('PATCH', '/cards/%d' % card['id'], self.card_body(board, True), auth=user, headers=self.maybe_stale(card['id']))
        elif op == 'move' and cards and cols:
            card = rng.choice(cards)
            body = {'column_id': rng.choice(cols)}
            if rng.random() < 0.7:
                body['position'] = rng.randint(0, 6)
            if rng.random() < 0.04:
                body['column_id'] = self.bad_value()
            r('POST', '/cards/%d/move' % card['id'], body, auth=user, headers=self.maybe_stale(card['id']))
        elif op == 'delete' and cards:
            card = rng.choice(cards)
            r('DELETE', '/cards/%d' % card['id'], auth=user, headers=self.maybe_stale(card['id']))
        elif op == 'read':
            if cards and rng.random() < 0.6:
                card = rng.choice(cards)
                headers = {'If-None-Match': rng.choice(['"%d"' % card['version'], '"%d"' % (card['version'] + 1), '*'])} \
                    if rng.random() < 0.5 else {}
                r('GET', '/cards/%d' % card['id'], auth=user, headers=headers)
            else:
                r('GET', '/boards/%d' % bid, auth=user)
        elif op == 'list':
            query = []
            if rng.random() < 0.5:
                query.append('limit=%d' % rng.choice([1, 2, 3, 5, 100, 0, 101]))
            if rng.random() < 0.3 and cols:
                query.append('column_id=%d' % rng.choice(cols))
            if rng.random() < 0.3:
                query.append('q=' + rng.choice(['a', 'alpha', 'ALPHA', 'x', 'text', 'stra', 'Note', '%C3%A9']))
            if rng.random() < 0.2:
                query.append('assignee_id=' + rng.choice(['none', str(self.ids[rng.choice(self.names)]), 'x']))
            if rng.random() < 0.2:
                query.append('label=' + rng.choice(['bug', 'ui', 'api', 'Bug']))
            if rng.random() < 0.3 and cards:
                query.append('cursor=c%d' % rng.choice(cards)['id'])
            if rng.random() < 0.02:
                query.append('cursor=zzz')
            r('GET', '/boards/%d/cards?%s' % (bid, '&'.join(query)), auth=user)
        elif op == 'activity':
            query = []
            if rng.random() < 0.5:
                query.append('limit=%d' % rng.choice([1, 2, 3, 5, 100]))
            if rng.random() < 0.3:
                query.append('action=' + rng.choice(['card_moved', 'card_updated', 'card_created', 'column_updated',
                                                      'member_removed', 'member_added', 'bogus']))
            if rng.random() < 0.2 and cards:
                query.append('card_id=%d' % rng.choice(cards)['id'])
            if rng.random() < 0.3 and sc.model.activity:
                query.append('cursor=c%d' % rng.choice(sc.model.activity)['id'])
            r('GET', '/boards/%d/activity?%s' % (bid, '&'.join(query)), auth=user)
        elif op == 'board_patch':
            r('PATCH', '/boards/%d' % bid, {'name': self.title()[:50]}, auth=user)
        else:
            r('GET', rng.choice(['/boards', '/me', '/boards?limit=2', '/cards/%d' % rng.randint(0, 40)]), auth=user)
        if self.restarts and rng.random() < 0.03:
            sc.restart(rng.choice(['term', 'kill']))

    def run(self, steps):
        for _ in range(steps):
            self.step()


def walk_case(seed_name, steps, restarts, users):
    def function(sc, rng):
        walker = Walker(sc, rng, restarts, users)
        # a seed board so most operations have something to work on
        board = sc.board(walker.names[0], 'seed board')
        for name in walker.names[1:]:
            sc.member(walker.names[0], board, name, rng.choice(['editor', 'editor', 'viewer']))
        for name in ('todo', 'doing', 'done'):
            sc.column(walker.names[0], board, name, wip=rng.choice([None, None, 3, 4]))
        walker.run(steps)
    function.__name__ = seed_name
    return function


for index, (steps, restarts, users) in enumerate([(150, False, 3), (220, False, 4), (300, False, 5), (200, True, 4),
                                                   (260, True, 3), (320, False, 4), (180, True, 5), (240, False, 3),
                                                   (400, True, 4), (200, False, 6), (280, False, 4), (350, True, 5)]):
    ALL.append(('random-walk-%02d' % (index + 1), walk_case('random_walk_%d' % index, steps, restarts, users)))


@scenario
def stress_many_cards_dense_positions(sc, rng):
    board, cols = setup_board(sc, columns=('a', 'b', 'c', 'd'))
    cards = []
    for index in range(70):
        column = rng.choice(cols)
        count = len(sc.model.columns[column]['cards'])
        response = sc.card('eddie', board, column, 'card %d' % index, position=rng.randint(0, count), expect=201)
        cards.append(response.body['id'])
    for _ in range(90):
        card = rng.choice(list(sc.model.cards))
        column = rng.choice(cols)
        same = sc.model.cards[card]['column_id'] == column
        size = len(sc.model.columns[column]['cards']) - (1 if same else 0)
        sc.req('POST', '/cards/%d/move' % card, {'column_id': column, 'position': rng.randint(0, size)}, auth='eddie',
               headers=sc.match(card), expect=200)
    for card in rng.sample(list(sc.model.cards), 25):
        sc.req('DELETE', '/cards/%d' % card, auth='eddie', headers=sc.match(card), expect=204)
    sc.req('GET', '/boards/%d' % board, auth='vera', expect=200)
    sc.restart('kill')
    sc.req('GET', '/boards/%d' % board, auth='vera', expect=200)
    sc.req('GET', '/boards/%d/cards?limit=100' % board, auth='vera', expect=200)
