def test_register_and_login(api):
    api.signup('alice')
    status, _, body = api.call('GET', '/me')
    assert status == 200 and body['username'] == 'alice'


def test_register_validation_lists_every_field(api):
    status, _, body = api.call('POST', '/register', {'username': 'A', 'password': 'x'})
    assert status == 422
    assert body['error']['fields'] == [{'field': 'username', 'code': 'too_short'},
                                       {'field': 'password', 'code': 'too_short'}]


def test_unauthenticated_requests_get_401(api):
    status, headers, body = api.call('GET', '/boards')
    assert status == 401 and headers['www-authenticate'] == 'Bearer'
    assert body['error']['code'] == 'unauthorized'


def test_board_and_columns(api):
    api.signup('alice')
    status, headers, board = api.call('POST', '/boards', {'name': 'Plan'})
    assert status == 201 and headers['location'] == '/boards/%d' % board['id']
    status, _, column = api.call('POST', '/boards/%d/columns' % board['id'], {'name': 'Todo', 'wip_limit': 1})
    assert status == 201 and column['position'] == 0 and column['card_count'] == 0


def test_cards_and_etags(api):
    api.signup('alice')
    board = api.call('POST', '/boards', {'name': 'Plan'})[2]['id']
    column = api.call('POST', '/boards/%d/columns' % board, {'name': 'Todo'})[2]['id']
    status, headers, card = api.call('POST', '/boards/%d/columns/%d/cards' % (board, column), {'title': 'First'})
    assert status == 201 and headers['etag'] == '"1"' and card['version'] == 1
    assert api.call('PATCH', '/cards/%d' % card['id'], {'title': 'Second'})[0] == 428
    status, headers, card = api.call('PATCH', '/cards/%d' % card['id'], {'title': 'Second'}, {'If-Match': '"1"'})
    assert status == 200 and headers['etag'] == '"2"'
    assert api.call('PATCH', '/cards/%d' % card['id'], {'title': 'Third'}, {'If-Match': '"1"'})[0] == 412


def test_wip_limit(api):
    api.signup('alice')
    board = api.call('POST', '/boards', {'name': 'Plan'})[2]['id']
    column = api.call('POST', '/boards/%d/columns' % board, {'name': 'Todo', 'wip_limit': 1})[2]['id']
    path = '/boards/%d/columns/%d/cards' % (board, column)
    assert api.call('POST', path, {'title': 'a'})[0] == 201
    status, _, body = api.call('POST', path, {'title': 'b'})
    assert status == 409 and body['error']['code'] == 'wip_limit_reached'
    assert body['error']['wip_limit'] == 1 and body['error']['count'] == 1


def test_move_keeps_positions_dense(api):
    api.signup('alice')
    board = api.call('POST', '/boards', {'name': 'Plan'})[2]['id']
    first = api.call('POST', '/boards/%d/columns' % board, {'name': 'A'})[2]['id']
    second = api.call('POST', '/boards/%d/columns' % board, {'name': 'B'})[2]['id']
    cards = [api.call('POST', '/boards/%d/columns/%d/cards' % (board, first), {'title': str(i)})[2]['id'] for i in range(3)]
    status, _, moved = api.call('POST', '/cards/%d/move' % cards[0], {'column_id': second}, {'If-Match': '"1"'})
    assert status == 200 and moved['position'] == 0 and moved['column_id'] == second
    view = api.call('GET', '/boards/%d' % board)[2]
    assert [c['position'] for c in view['columns'][0]['cards']] == [0, 1]


def test_data_survives_restart(server):
    api = server.start()
    api.signup('alice')
    board = api.call('POST', '/boards', {'name': 'Plan'})[2]['id']
    server.stop()
    api = server.start()
    status, _, body = api.call('POST', '/login', {'username': 'alice', 'password': 'password-alice'})
    assert status == 200
    api.token = body['token']
    assert api.call('GET', '/boards/%d' % board)[2]['name'] == 'Plan'


def test_expired_token(api):
    api.signup('alice')
    status, _, body = api.call('GET', '/me', now='2030-01-01T01:00:00Z')
    assert status == 401 and body['error']['code'] == 'token_expired'


def test_unknown_route_and_method(api):
    assert api.call('GET', '/nope')[0] == 404
    status, headers, _ = api.call('PUT', '/boards')
    assert status == 405 and headers['allow'] == 'GET, POST'
