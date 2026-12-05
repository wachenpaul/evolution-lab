"""HTTP layer of the shortener."""
import json
import os
import re
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .service import ApiError, Store, parse_time

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')
CODE = r'(?P<code>[A-Za-z0-9_-]{3,32})'
API_ROUTES = [
    (r'/api/links', 'links', ('GET', 'POST')),
    (r'/api/links/%s' % CODE, 'link', ('DELETE', 'GET', 'PATCH')),
    (r'/api/links/%s/stats' % CODE, 'stats', ('GET',)),
    (r'/api/links/%s/clicks\.csv' % CODE, 'export', ('GET',)),
    (r'/api/admin/links', 'admin_links', ('GET',)),
]


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def respond(self, status, headers, body):
        if isinstance(body, bytes):
            payload = body
        elif body is None or status == 204:
            payload = b''
        else:
            payload = json.dumps(body).encode()
            headers = {'Content-Type': 'application/json; charset=utf-8', **headers}
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(payload)

    def static(self, name, content_type):
        with open(os.path.join(STATIC, name), 'rb') as handle:
            return 200, {'Content-Type': content_type, 'Cache-Control': 'no-store'}, handle.read()

    def handle_any(self):
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length) if length else b''
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = {}
        for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
            query.setdefault(key, value)
        headers = {key.lower(): value for key, value in self.headers.items()}
        store = self.server.store
        host = headers.get('host', 'localhost')
        route, groups, methods = None, {}, ()
        for pattern, name, allowed in API_ROUTES:
            match = re.fullmatch(pattern, path)
            if match:
                route, groups, methods = name, match.groupdict(), allowed
                break
        if route is None and path in ('/admin', '/admin.js', '/health'):
            route, methods = path[1:], ('GET',)
        elif route is None and re.fullmatch('/' + CODE, path):
            route, groups, methods = 'redirect', {'code': path[1:]}, ('GET', 'HEAD')
        if route is None:
            return self.respond(404, {}, ApiError(404, 'not_found').payload())
        if self.command not in methods:
            return self.respond(405, {'Allow': ', '.join(methods)}, ApiError(405, 'method_not_allowed').payload())
        with store.lock:
            store.now = parse_time(headers.get('x-test-now', '')) or int(time.time())
            extra = {}
            try:
                if route == 'redirect':
                    result = store.redirect(groups['code'], headers, self.command)
                elif route == 'admin':
                    result = self.static('admin.html', 'text/html; charset=utf-8')
                elif route == 'admin.js':
                    result = self.static('admin.js', 'text/javascript; charset=utf-8')
                elif route == 'health':
                    result = (200, {}, {'status': 'ok'})
                else:
                    token = store.authenticate(headers)
                    extra = store.rate_limit(token)
                    if route == 'links':
                        result = store.create(token, raw, host) if self.command == 'POST' else store.list(token, query, host)
                    elif route == 'link':
                        result = {'GET': lambda: store.get(token, groups['code'], host),
                                  'PATCH': lambda: store.patch(token, groups['code'], raw, host),
                                  'DELETE': lambda: store.delete(token, groups['code'])}[self.command]()
                    elif route == 'stats':
                        result = store.stats(token, groups['code'], query)
                    elif route == 'export':
                        result = store.export(token, groups['code'])
                    else:
                        result = store.admin_list(token, query, host)
            except ApiError as failure:
                result = (failure.status, {**extra, **failure.headers}, failure.payload())
                if failure.status == 429:
                    result = (429, failure.headers, failure.payload())
        status, headers_out, body = result
        self.respond(status, {**extra, **headers_out}, body)

    def handle_safely(self):
        try:
            self.handle_any()
        except Exception as error:  # noqa: BLE001
            print('internal error:', repr(error), file=sys.stderr)
            self.respond(500, {}, {'error': {'code': 'internal_error', 'message': 'internal error'}})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = handle_safely


def make_server(host, port, data_dir, admin_token, limit, window):
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.store = Store(data_dir, admin_token, limit, window)
    return server
