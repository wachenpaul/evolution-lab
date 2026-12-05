"""HTTP layer. Only a few routes are implemented so far."""
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .store import Store
from .urlnorm import normalize


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def reply(self, status, body=None, headers=None):
        payload = b'' if body is None else json.dumps(body).encode()
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        if body is not None:
            self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(payload)

    def error(self, status, code, **extra):
        self.reply(status, {'error': {'code': code, 'message': code, **extra}})

    def owner(self):
        match = re.fullmatch(r'Bearer ([A-Za-z0-9_-]{8,64})', self.headers.get('Authorization', ''))
        return match.group(1) if match else None

    def route(self):
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length) if length else b''
        path = self.path.split('?')[0]
        store = self.server.store
        host = self.headers.get('Host', 'localhost')
        if path == '/health':
            return self.reply(200, {'status': 'ok'})
        if path == '/api/links':
            owner = self.owner()
            if owner is None:
                return self.error(401, 'unauthorized')
            if self.command == 'POST':
                try:
                    data = json.loads(raw)
                except ValueError:
                    return self.error(400, 'invalid_json')
                url, problem = normalize(data.get('url', ''))
                if problem:
                    return self.error(422, 'validation_failed', fields=[{'field': 'url', 'code': problem}])
                code = data.get('alias') or store.new_code()
                if code in store.links:
                    return self.error(409, 'alias_taken')
                link = store.add(owner, code, url)
                return self.reply(201, store.view(link, host), {'Location': '/api/links/' + code})
            if self.command == 'GET':
                items = [store.view(l, host) for l in store.links.values() if l['owner'] == owner]
                return self.reply(200, {'items': items, 'next_cursor': None})
        match = re.fullmatch(r'/([A-Za-z0-9_-]{3,32})', path)
        if match and self.command == 'GET':
            link = store.links.get(match.group(1))
            if link is None:
                return self.error(404, 'not_found')
            return self.reply(302, None, {'Location': link['url']})
        return self.error(404, 'not_found')

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = route


def make_server(host, port, args):
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.store = Store()
    server.args = args
    return server
