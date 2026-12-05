"""Business logic. Everything is kept in memory for now (TODO: persist in --data-dir with sqlite3)."""
import json
import secrets
import time

from . import validation as v
from .errors import ApiError


class Service:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.users, self.tokens, self.boards = {}, {}, {}

    def fail(self, status, code, **extra):
        raise ApiError(status, code, **extra)

    def parse_body(self, raw):
        try:
            return json.loads(raw.decode('utf-8'))
        except ValueError:
            self.fail(400, 'invalid_json')

    def authenticate(self, headers):
        header = headers.get('authorization', '')
        if not header.startswith('Bearer '):
            self.fail(401, 'unauthorized')
        token = self.tokens.get(header[7:])
        if token is None:
            self.fail(401, 'invalid_token')
        return token['user']

    def register(self, method, headers, query, raw, ids):
        body = self.parse_body(raw)
        problems = v.check_fields(body, [('username', True, False, v.string(3, 20)),
                                         ('password', True, False, v.string(8, 64))])
        if problems:
            self.fail(422, 'validation_failed', fields=problems)
        if body['username'] in self.users:
            self.fail(409, 'username_taken')
        user = {'id': len(self.users) + 1, 'username': body['username'], 'password': body['password']}
        self.users[body['username']] = user
        return 201, {}, {'id': user['id'], 'username': user['username']}

    def login(self, method, headers, query, raw, ids):
        body = self.parse_body(raw)
        user = self.users.get(body.get('username'))
        if user is None or user['password'] != body.get('password'):
            self.fail(401, 'invalid_credentials')
        token = secrets.token_hex(16)
        self.tokens[token] = {'user': user['id'], 'expires': time.time() + 3600}
        return 200, {}, {'token': token, 'expires_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() + 3600))}

    def me(self, method, headers, query, raw, ids):
        user = self.authenticate(headers)
        name = next(u['username'] for u in self.users.values() if u['id'] == user)
        return 200, {}, {'id': user, 'username': name}

    def boards(self, method, headers, query, raw, ids):
        user = self.authenticate(headers)
        if method == 'POST':
            body = self.parse_body(raw)
            board = {'id': len(self.boards) + 1, 'name': body.get('name', ''), 'owner_id': user,
                     'created_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'role': 'owner'}
            self.boards[board['id']] = board
            return 201, {}, board
        return 200, {}, {'items': [b for b in self.boards.values() if b['owner_id'] == user], 'next_cursor': None}

    def board(self, method, headers, query, raw, ids):
        self.fail(501, 'not_implemented')
