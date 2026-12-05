"""HTTP layer: routing and JSON responses. Business logic lives in service.py."""
import json
import re
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .errors import ApiError
from .service import Service

ROUTES = [
    (r'/register', 'register', ('POST',)),
    (r'/login', 'login', ('POST',)),
    (r'/me', 'me', ('GET',)),
    (r'/boards', 'boards', ('GET', 'POST')),
    (r'/boards/(\d+)', 'board', ('GET', 'PATCH', 'DELETE')),
]


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def respond(self, status, headers, body):
        payload = b'' if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def handle_any(self):
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length) if length else b''
        parsed = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        headers = {key.lower(): value for key, value in self.headers.items()}
        for pattern, name, methods in ROUTES:
            match = re.fullmatch(pattern, parsed.path)
            if match:
                break
        else:
            return self.respond(404, {}, ApiError(404, 'not_found').payload())
        if self.command not in methods:
            return self.respond(405, {}, ApiError(405, 'method_not_allowed').payload())
        try:
            result = getattr(self.server.service, name)(self.command, headers, query, raw,
                                                        [int(x) for x in match.groups()])
        except ApiError as failure:
            result = (failure.status, failure.headers, failure.payload())
        except Exception as error:  # noqa: BLE001
            print('internal error:', repr(error), file=sys.stderr)
            result = (500, {}, {'error': {'code': 'internal_error', 'message': 'internal error'}})
        self.respond(*result)

    do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = handle_any


def make_server(host, port, data_dir):
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.service = Service(data_dir)
    return server
