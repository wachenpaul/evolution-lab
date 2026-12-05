"""HTTP layer of the notes app."""
import json
import os
import re
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .service import ApiError, Store

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')
TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8'}
ID = r'(0|[1-9][0-9]*)'
ROUTES = [
    (r'/api/notes', 'notes', ('GET', 'POST')),
    (r'/api/notes/%s' % ID, 'note', ('DELETE', 'GET', 'PATCH', 'PUT')),
    (r'/api/notes/%s/restore' % ID, 'restore', ('POST',)),
    (r'/api/tags', 'tags', ('GET',)),
    (r'/api/render', 'render', ('POST',)),
    (r'/api/test/clock', 'clock', ('POST',)),
]


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def send(self, status, headers, payload):
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def respond(self, status, headers, body):
        self.send(status, {'Content-Type': 'application/json; charset=utf-8', **headers}, json.dumps(body).encode())

    def serve_static(self):
        path = urllib.parse.urlsplit(self.path).path
        name = 'index.html' if path == '/' else path[len('/static/'):] if path.startswith('/static/') else None
        if self.command != 'GET' or name is None or '/' in name or name.startswith('.') \
                or not os.path.isfile(os.path.join(STATIC, name)):
            return False
        with open(os.path.join(STATIC, name), 'rb') as handle:
            payload = handle.read()
        self.send(200, {'Content-Type': TYPES.get(os.path.splitext(name)[1], 'application/octet-stream'),
                        'Cache-Control': 'no-store'}, payload)
        return True

    def handle_any(self):
        if self.serve_static():
            return
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length) if length else b''
        parsed = urllib.parse.urlsplit(self.path)
        query = {}
        for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
            query.setdefault(key, value)
        for pattern, name, methods in ROUTES:
            match = re.fullmatch(pattern, parsed.path)
            if match:
                break
        else:
            return self.respond(404, {}, ApiError(404, 'not_found').payload())
        if self.command not in methods:
            return self.respond(405, {'Allow': ', '.join(methods)}, ApiError(405, 'method_not_allowed').payload())
        store = self.server.store
        ids = [int(x) for x in match.groups()]
        with store.lock:
            try:
                store.db.execute('BEGIN IMMEDIATE')
                if name == 'notes':
                    result = store.list_notes(query) if self.command == 'GET' else store.create(raw)
                elif name == 'note':
                    result = {'GET': lambda: store.get(ids[0]), 'PUT': lambda: store.replace(ids[0], raw),
                              'PATCH': lambda: store.patch(ids[0], raw), 'DELETE': lambda: store.delete(ids[0])}[self.command]()
                elif name == 'restore':
                    result = store.restore(ids[0])
                elif name == 'tags':
                    result = store.tags(query)
                elif name == 'render':
                    result = store.render(raw)
                else:
                    result = store.set_clock(raw)
                store.db.execute('COMMIT')
            except ApiError as failure:
                store.db.execute('ROLLBACK')
                result = (failure.status, failure.headers, failure.payload())
            except Exception:
                store.db.execute('ROLLBACK')
                raise
        self.respond(*result)

    def handle_safely(self):
        try:
            self.handle_any()
        except Exception as error:  # noqa: BLE001
            print('internal error:', repr(error), file=sys.stderr)
            self.respond(500, {}, {'error': {'code': 'internal_error', 'message': 'internal error'}})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = handle_safely


def make_server(host, port, data_dir, now):
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.store = Store(data_dir, now)
    return server
