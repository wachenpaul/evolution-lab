def test_create_and_get(server):
    status, note = server.call('POST', '/api/notes', {'title': 'Hello', 'body': 'World', 'tags': ['Work']})
    assert status == 201
    assert note['id'] == 1 and note['version'] == 1 and note['tags'] == ['work']
    assert note['created_at'] == '2030-01-01T00:00:00Z'
    assert server.call('GET', '/api/notes/1')[1]['title'] == 'Hello'


def test_render_headings_lists_and_escaping(server):
    status, body = server.call('POST', '/api/render', {'markdown': '# Hi\n\n- a\n- b\n\n`x<y` "q"'})
    assert status == 200
    assert body['html'] == '<h1>Hi</h1>\n<ul><li>a</li><li>b</li></ul>\n<p><code>x&lt;y</code> &quot;q&quot;</p>'


def test_put_requires_matching_version(server):
    server.call('POST', '/api/notes', {'title': 'a'})
    assert server.call('PUT', '/api/notes/1', {'title': 'b', 'version': 1})[0] == 200
    status, body = server.call('PUT', '/api/notes/1', {'title': 'c', 'version': 1})
    assert status == 409 and body['error']['code'] == 'version_conflict'
    assert body['error']['current']['title'] == 'b'


def test_search_is_case_insensitive_with_negation(server):
    server.call('POST', '/api/notes', {'title': 'Alpha', 'body': 'beta'})
    server.call('POST', '/api/notes', {'title': 'Gamma', 'body': 'ALPHA'})
    titles = lambda q: [n['title'] for n in server.call('GET', '/api/notes?q=' + q)[1]['items']]  # noqa: E731
    assert sorted(titles('alpha')) == ['Alpha', 'Gamma']
    assert titles('alpha+-beta') == ['Gamma']


def test_tag_autocomplete(server):
    server.call('POST', '/api/notes', {'tags': ['work', 'wip']})
    server.call('POST', '/api/notes', {'tags': ['work']})
    status, body = server.call('GET', '/api/tags?prefix=w')
    assert body['items'] == [{'tag': 'work', 'count': 2}, {'tag': 'wip', 'count': 1}]


def test_undo_window_uses_the_test_clock(server):
    server.call('POST', '/api/notes', {'title': 'x'})
    assert server.call('DELETE', '/api/notes/1')[1]['undo_until'] == '2030-01-01T00:00:10Z'
    server.call('POST', '/api/test/clock', {'now': '2030-01-01T00:00:09Z'})
    assert server.call('POST', '/api/notes/1/restore')[0] == 200
    server.call('DELETE', '/api/notes/1')
    server.call('POST', '/api/test/clock', {'now': '2030-01-01T00:00:19Z'})
    assert server.call('POST', '/api/notes/1/restore')[0] == 410


def test_notes_survive_a_restart(server):
    server.call('POST', '/api/notes', {'title': 'persisted'})
    server.stop()
    server.start()
    assert server.call('GET', '/api/notes')[1]['items'][0]['title'] == 'persisted'
