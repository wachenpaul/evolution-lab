import pytest

TOKEN = 'visible-test-token'


def test_health(service):
    status, _, body = service.call('GET', '/health')
    assert status == 200 and body == {'status': 'ok'}


def test_create_and_redirect(service):
    status, headers, body = service.call('POST', '/api/links', {'url': 'https://example.com/a'}, TOKEN, {'Host': 'sho.rt'})
    assert status == 201
    code = body['code']
    assert len(code) == 7 and body['short_url'] == 'http://sho.rt/' + code
    assert headers['location'] == '/api/links/' + code
    status, headers, _ = service.call('GET', '/' + code)
    assert status == 302 and headers['location'] == 'https://example.com/a'


def test_custom_alias_and_conflict(service):
    assert service.call('POST', '/api/links', {'url': 'http://a.example/', 'alias': 'Docs'}, TOKEN)[0] == 201
    status, _, body = service.call('POST', '/api/links', {'url': 'http://b.example/', 'alias': 'docs'}, 'another-token-1')
    assert status == 409 and body['error']['code'] == 'alias_taken'
    assert service.call('GET', '/docs')[0] == 302


def test_url_normalization_example(service):
    status, _, body = service.call('POST', '/api/links', {
        'url': 'HTTP://Example.COM:80/a/./b/../c?utm_source=x&a=1&&B=%7e#frag', 'alias': 'norm'}, TOKEN)
    assert status == 201 and body['url'] == 'http://example.com/a/c?a=1&B=~'


@pytest.mark.parametrize('url', ['ftp://example.com/', 'http://user@example.com/', 'http://example/', 'http://a.b:70000/'])
def test_invalid_urls_are_rejected(service, url):
    status, _, body = service.call('POST', '/api/links', {'url': url}, TOKEN)
    assert status == 422
    assert body['error']['fields'] == [{'field': 'url', 'code': 'invalid_value'}]


def test_authentication_is_required(service):
    status, headers, body = service.call('GET', '/api/links')
    assert status == 401 and headers['www-authenticate'] == 'Bearer' and body['error']['code'] == 'unauthorized'


def test_permanent_links_redirect_with_301(service):
    status, _, body = service.call('POST', '/api/links', {'url': 'http://a.example/', 'alias': 'perm', 'permanent': True}, TOKEN)
    assert status == 201
    status, headers, _ = service.call('GET', '/perm')
    assert status == 301 and headers['cache-control'] == 'public, max-age=86400'


def test_rate_limit_headers(limited):
    for remaining in (2, 1, 0):
        status, headers, _ = limited.call('GET', '/api/links', token=TOKEN)
        assert status == 200 and headers['x-ratelimit-remaining'] == str(remaining)
    status, headers, body = limited.call('GET', '/api/links', token=TOKEN)
    assert status == 429 and body['error']['code'] == 'rate_limited' and int(headers['retry-after']) >= 1


def test_data_survives_restart(tmp_path):
    from conftest import Service
    first = Service(tmp_path / 'data')
    try:
        assert first.call('POST', '/api/links', {'url': 'http://a.example/', 'alias': 'kept'}, TOKEN)[0] == 201
    finally:
        first.process.kill()
        first.process.wait()
    second = Service(tmp_path / 'data')
    try:
        assert second.call('GET', '/api/links/kept', token=TOKEN)[0] == 200
    finally:
        second.stop()
