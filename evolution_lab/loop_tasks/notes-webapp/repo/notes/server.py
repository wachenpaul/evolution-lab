"""HTTP layer of the notes app (routing skeleton)."""
import json
import os
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .service import ApiError, Store

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def send(self, status, content_type, payload):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def respond(self, status, body):
        self.send(status, 'application/json', json.dumps(body).encode())

    def handle_any(self):
        path = urllib.parse.urlsplit(self.path).path
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
        if self.command == 'GET' and path in ('/', '/static/app.js'):
            name = 'index.html' if path == '/' else 'app.js'
            with open(os.path.join(STATIC, name), 'rb') as handle:
                return self.send(200, 'text/html' if name.endswith('html') else 'text/javascript', handle.read())
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length) if length else b''
        store = self.server.store
        try:
            match = re.fullmatch(r'/api/notes/(\d+)', path)
            if path == '/api/notes' and self.command == 'GET':
                result = store.list_notes(query)
            elif path == '/api/notes' and self.command == 'POST':
                result = store.create(raw)
            elif match and self.command == 'GET':
                result = store.get(int(match.group(1)))
            elif match and self.command == 'PUT':
                result = store.replace(int(match.group(1)), raw)
            elif path == '/api/render' and self.command == 'POST':
                result = store.render(raw)
            else:
                raise ApiError(404, 'not_found')
            self.respond(result[0], result[2])
        except ApiError as failure:
            self.respond(failure.status, failure.payload())

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_any


def make_server(host, port, data_dir, now):
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.store = Store(data_dir, now)
    return server
