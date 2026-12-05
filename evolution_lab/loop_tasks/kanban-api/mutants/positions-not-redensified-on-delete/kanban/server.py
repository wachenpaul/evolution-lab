"""HTTP layer: routing, JSON responses, transaction handling."""
import calendar
import json
import re
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .db import Database
from .errors import ApiError
from .service import Service

ID = r'(0|[1-9][0-9]*)'
ROUTES = [
    (r'/register', 'register', ('POST',)),
    (r'/login', 'login', ('POST',)),
    (r'/logout', 'logout', ('POST',)),
    (r'/me', 'me', ('GET',)),
    (r'/boards', 'boards', ('GET', 'POST')),
    (r'/boards/%s' % ID, 'board', ('GET', 'PATCH', 'DELETE')),
    (r'/boards/%s/members' % ID, 'members', ('GET', 'POST')),
    (r'/boards/%s/members/%s' % (ID, ID), 'member', ('PATCH', 'DELETE')),
    (r'/boards/%s/columns' % ID, 'columns', ('POST',)),
    (r'/boards/%s/columns/%s' % (ID, ID), 'column', ('PATCH', 'DELETE')),
    (r'/boards/%s/columns/%s/cards' % (ID, ID), 'column_cards', ('POST',)),
    (r'/boards/%s/cards' % ID, 'cards', ('GET',)),
    (r'/boards/%s/activity' % ID, 'activity', ('GET',)),
    (r'/cards/%s' % ID, 'card', ('GET', 'PATCH', 'DELETE')),
    (r'/cards/%s/move' % ID, 'card_move', ('POST',)),
]


def parse_now(text):
    try:
        return calendar.timegm(time.strptime(text, '%Y-%m-%dT%H:%M:%SZ'))
    except (TypeError, ValueError):
        return int(time.time())


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'kanban'

    def log_message(self, *args):
        pass

    def respond(self, status, headers, body):
        payload = b'' if body is None or status in (204, 304) else json.dumps(body).encode()
        self.send_response(status)
        if payload:
            self.send_header('Content-Type', 'application/json; charset=utf-8')
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        if payload and self.command != 'HEAD':
            self.wfile.write(payload)

    def handle_any(self):
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length) if length else b''
        parsed = urllib.parse.urlsplit(self.path)
        query = {}
        for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
            query.setdefault(key, value)
        headers = {key.lower(): value for key, value in self.headers.items()}
        for pattern, name, methods in ROUTES:
            match = re.fullmatch(pattern, parsed.path)
            if match:
                break
        else:
            return self.respond(404, {}, ApiError(404, 'not_found').payload())
        if self.command not in methods:
            return self.respond(405, {'Allow': ', '.join(sorted(methods))},
                                ApiError(405, 'method_not_allowed').payload())
        ids = [min(int(x), 2 ** 63 - 1) for x in match.groups()]  # larger ids can never exist
        db = self.server.db
        with db.lock:
            service = self.server.service
            service.now = parse_now(headers.get('x-test-now'))
            db.run('BEGIN IMMEDIATE')
            try:
                handler = getattr(service, name)
                if name in ('register', 'login', 'logout', 'me'):
                    result = handler(headers, query, raw, ids)
                else:
                    result = handler(self.command, headers, query, raw, ids)
                db.run('COMMIT')
            except ApiError as failure:
                db.run('ROLLBACK')
                result = (failure.status, failure.headers, failure.payload())
            except Exception:
                db.run('ROLLBACK')
                raise
        self.respond(*result)

    def handle_safely(self):
        try:
            self.handle_any()
        except Exception as error:  # noqa: BLE001
            print('internal error:', repr(error), file=sys.stderr)
            self.respond(500, {}, {'error': {'code': 'internal_error', 'message': 'internal error'}})

    do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = do_HEAD = do_OPTIONS = handle_safely


def make_server(host, port, data_dir):
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.db = Database(data_dir)
    server.service = Service(server.db)
    return server
