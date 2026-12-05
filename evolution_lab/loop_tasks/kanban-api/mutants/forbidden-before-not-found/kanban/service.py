"""Business logic of the kanban API. Every public method returns (status, headers, body)."""
import calendar
import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.parse

from . import validation as v
from .errors import ApiError

TOKEN_TTL = 3600
ACTIONS = ('board_renamed', 'column_created', 'column_updated', 'column_deleted', 'card_created', 'card_updated',
           'card_moved', 'card_deleted', 'member_added', 'member_updated', 'member_removed')


def iso(epoch):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(epoch))


def hash_password(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 2000).hex()


class Service:
    def __init__(self, db):
        self.db = db
        self.now = 0

    # ------------------------------------------------------------ helpers
    def fail(self, status, code, headers=None, **extra):
        raise ApiError(status, code, headers, **extra)

    def parse_body(self, raw):
        try:
            value = json.loads(raw.decode('utf-8')) if raw else None
        except (ValueError, UnicodeDecodeError):
            value = None
        if not isinstance(value, dict):
            self.fail(400, 'invalid_json')
        return value

    def require_valid(self, problems):
        if problems:
            self.fail(422, 'validation_failed', fields=problems)

    def authenticate(self, headers):
        match = re.fullmatch(r'(?i:bearer) ([^ ]+)', headers.get('authorization', ''))
        challenge = {'WWW-Authenticate': 'Bearer'}
        if not match:
            self.fail(401, 'unauthorized', challenge)
        row = self.db.one('SELECT * FROM tokens WHERE token = ?', match.group(1))
        if row is None:
            self.fail(401, 'invalid_token', challenge)
        if self.now >= row['expires']:
            self.fail(401, 'token_expired', challenge)
        return row['user_id'], match.group(1)

    def board_access(self, user, board_id):
        row = self.db.one('SELECT b.*, m.role FROM boards b JOIN members m ON m.board_id = b.id '
                          'WHERE b.id = ? AND m.user_id = ?', board_id, user)
        if row is None:
            if self.db.one('SELECT 1 FROM boards WHERE id = ?', board_id):
                self.fail(403, 'forbidden')
            self.fail(404, 'not_found')
        return row

    def need(self, board, *roles):
        if board['role'] not in roles:
            self.fail(403, 'forbidden')

    def log(self, board_id, actor, action, card_id, details):
        self.db.run('INSERT INTO activity (board_id, at, actor_id, action, card_id, details) VALUES (?,?,?,?,?,?)',
                    board_id, iso(self.now), actor, action, card_id, json.dumps(details))

    def int_param(self, query, name, low=None, high=None):
        if name not in query:
            return None, None
        text = query[name]
        if not re.fullmatch(r'-?(0|[1-9][0-9]*)', text):
            return None, 'wrong_type'
        number = int(text)
        if (low is not None and number < low) or (high is not None and number > high):
            return number, 'out_of_range'
        return number, None

    def cursor(self, query):
        text = query.get('cursor')
        if text is None:
            return None
        if not re.fullmatch(r'c(0|[1-9][0-9]*)', text):
            self.fail(400, 'invalid_cursor')
        return int(text[1:])

    def paginate(self, items, limit, cursor, descending):
        items = sorted(items, key=lambda item: item['id'], reverse=descending)
        if cursor is not None:
            items = [i for i in items if (i['id'] < cursor if descending else i['id'] > cursor)]
        size = 20 if limit is None else limit
        chunk = items[:size]
        return chunk, ('c%d' % chunk[-1]['id'] if len(items) > size else None)

    # ------------------------------------------------------------ views
    def card_view(self, row):
        return {'id': row['id'], 'board_id': row['board_id'], 'column_id': row['column_id'],
                'position': row['position'], 'title': row['title'], 'description': row['description'],
                'labels': json.loads(row['labels']), 'assignee_id': row['assignee_id'], 'due_date': row['due_date'],
                'created_by': row['created_by'], 'created_at': row['created_at'], 'updated_at': row['updated_at'],
                'version': row['version']}

    def column_view(self, row, cards=False):
        count = self.db.one('SELECT COUNT(*) AS n FROM cards WHERE column_id = ?', row['id'])['n']
        view = {'id': row['id'], 'board_id': row['board_id'], 'name': row['name'], 'wip_limit': row['wip_limit'],
                'position': row['position'], 'card_count': count}
        if cards:
            view['cards'] = [self.card_view(c) for c in
                             self.db.all('SELECT * FROM cards WHERE column_id = ? ORDER BY position', row['id'])]
        return view

    def board_view(self, row):
        return {'id': row['id'], 'name': row['name'], 'owner_id': row['owner_id'], 'created_at': row['created_at'],
                'role': row['role']}

    @staticmethod
    def etag(row):
        return '"%d"' % row['version']

    # ------------------------------------------------------------ ordering helpers
    def column_order(self, board_id):
        return [r['id'] for r in self.db.all('SELECT id FROM columns WHERE board_id = ? ORDER BY position', board_id)]

    def write_column_order(self, ids):
        for index, column_id in enumerate(ids):
            self.db.run('UPDATE columns SET position = ? WHERE id = ?', index, column_id)

    def card_order(self, column_id):
        return [r['id'] for r in self.db.all('SELECT id FROM cards WHERE column_id = ? ORDER BY position', column_id)]

    def write_card_order(self, column_id, ids):
        for index, card_id in enumerate(ids):
            self.db.run('UPDATE cards SET position = ?, column_id = ? WHERE id = ?', index, column_id, card_id)

    # ------------------------------------------------------------ auth routes
    def register(self, headers, query, raw, ids):
        body = self.parse_body(raw)
        self.require_valid(v.check_fields(body, [('username', True, False, v.username),
                                                 ('password', True, False, v.string(8, 64))]))
        if self.db.one('SELECT 1 FROM users WHERE username = ?', body['username']):
            self.fail(409, 'username_taken')
        salt = secrets.token_hex(8)
        cursor = self.db.run('INSERT INTO users (username, salt, hash) VALUES (?,?,?)', body['username'], salt,
                             hash_password(body['password'], salt))
        return 201, {}, {'id': cursor.lastrowid, 'username': body['username']}

    def login(self, headers, query, raw, ids):
        body = self.parse_body(raw)
        free = v.string(0, 10 ** 6)
        self.require_valid(v.check_fields(body, [('username', True, False, free), ('password', True, False, free)]))
        row = self.db.one('SELECT * FROM users WHERE username = ?', body['username'])
        if row is None or not hmac.compare_digest(row['hash'], hash_password(body['password'], row['salt'])):
            self.fail(401, 'invalid_credentials', {'WWW-Authenticate': 'Bearer'})
        token = secrets.token_hex(16)
        self.db.run('INSERT INTO tokens (token, user_id, expires) VALUES (?,?,?)', token, row['id'],
                    self.now + TOKEN_TTL)
        return 200, {}, {'token': token, 'expires_at': iso(self.now + TOKEN_TTL)}

    def logout(self, headers, query, raw, ids):
        _, token = self.authenticate(headers)
        self.db.run('DELETE FROM tokens WHERE token = ?', token)
        return 204, {}, None

    def me(self, headers, query, raw, ids):
        user, _ = self.authenticate(headers)
        return 200, {}, {'id': user, 'username': self.db.one('SELECT username FROM users WHERE id = ?', user)['username']}

    # ------------------------------------------------------------ boards
    def boards(self, method, headers, query, raw, ids):
        user, _ = self.authenticate(headers)
        if method == 'POST':
            body = self.parse_body(raw)
            self.require_valid(v.check_fields(body, [('name', True, False, v.string(1, 50))]))
            cursor = self.db.run('INSERT INTO boards (name, owner_id, created_at) VALUES (?,?,?)', body['name'], user,
                                 iso(self.now))
            self.db.run("INSERT INTO members VALUES (?,?,'owner')", cursor.lastrowid, user)
            row = self.board_access(user, cursor.lastrowid)
            return 201, {'Location': '/boards/%d' % row['id']}, self.board_view(row)
        cursor = self.cursor(query)
        limit, code = self.int_param(query, 'limit', 1, 100)
        self.require_valid([{'field': 'limit', 'code': code}] if code else [])
        rows = self.db.all('SELECT b.*, m.role FROM boards b JOIN members m ON m.board_id = b.id '
                           'WHERE m.user_id = ?', user)
        chunk, nxt = self.paginate([self.board_view(r) for r in rows], limit, cursor, False)
        return 200, {}, {'items': chunk, 'next_cursor': nxt}

    def board(self, method, headers, query, raw, ids):
        user, _ = self.authenticate(headers)
        board = self.board_access(user, ids[0])
        if method == 'GET':
            view = self.board_view(board)
            view['columns'] = [self.column_view(c, True) for c in
                               self.db.all('SELECT * FROM columns WHERE board_id = ? ORDER BY position', board['id'])]
            return 200, {}, view
        self.need(board, 'owner')
        if method == 'DELETE':
            for table in ('cards', 'columns', 'members', 'activity'):
                self.db.run('DELETE FROM %s WHERE board_id = ?' % table, board['id'])
            self.db.run('DELETE FROM boards WHERE id = ?', board['id'])
            return 204, {}, None
        body = self.parse_body(raw)
        self.require_valid(v.check_fields(body, [('name', False, False, v.string(1, 50))]))
        if 'name' in body and body['name'] != board['name']:
            self.db.run('UPDATE boards SET name = ? WHERE id = ?', body['name'], board['id'])
            self.log(board['id'], user, 'board_renamed', None, {'name': body['name']})
        return 200, {}, self.board_view(self.board_access(user, board['id']))

    # ------------------------------------------------------------ members
    def members(self, method, headers, query, raw, ids):
        user, _ = self.authenticate(headers)
        board = self.board_access(user, ids[0])
        if method == 'GET':
            rows = self.db.all('SELECT m.user_id, u.username, m.role FROM members m JOIN users u ON u.id = m.user_id '
                               'WHERE m.board_id = ? ORDER BY m.user_id', board['id'])
            return 200, {}, {'items': [dict(r) for r in rows]}
        self.need(board, 'owner')
        body = self.parse_body(raw)
        self.require_valid(v.check_fields(body, [('username', True, False, v.string(0, 10 ** 6)),
                                                 ('role', True, False, v.enum('editor', 'viewer'))]))
        target = self.db.one('SELECT * FROM users WHERE username = ?', body['username'])
        if target is None:
            self.fail(404, 'user_not_found')
        if self.db.one('SELECT 1 FROM members WHERE board_id = ? AND user_id = ?', board['id'], target['id']):
            self.fail(409, 'already_member')
        self.db.run('INSERT INTO members VALUES (?,?,?)', board['id'], target['id'], body['role'])
        self.log(board['id'], user, 'member_added', None, {'user_id': target['id'], 'role': body['role']})
        return 201, {}, {'user_id': target['id'], 'username': target['username'], 'role': body['role']}

    def member(self, method, headers, query, raw, ids):
        user, _ = self.authenticate(headers)
        board = self.board_access(user, ids[0])
        target = self.db.one('SELECT m.user_id, m.role, u.username FROM members m JOIN users u ON u.id = m.user_id '
                             'WHERE m.board_id = ? AND m.user_id = ?', board['id'], ids[1])
        if target is None:
            self.fail(404, 'not_found')
        if method == 'DELETE':
            if user != target['user_id']:
                self.need(board, 'owner')
            if target['user_id'] == board['owner_id']:
                self.fail(409, 'owner_immutable')
            self.db.run('DELETE FROM members WHERE board_id = ? AND user_id = ?', board['id'], target['user_id'])
            freed = [r['id'] for r in self.db.all('SELECT id FROM cards WHERE board_id = ? AND assignee_id = ? '
                                                  'ORDER BY id', board['id'], target['user_id'])]
            for card_id in freed:
                self.db.run('UPDATE cards SET assignee_id = NULL, version = version + 1, updated_at = ? WHERE id = ?',
                            iso(self.now), card_id)
            self.log(board['id'], user, 'member_removed', None,
                     {'user_id': target['user_id'], 'role': target['role'], 'unassigned_card_ids': freed})
            return 204, {}, None
        self.need(board, 'owner')
        body = self.parse_body(raw)
        self.require_valid(v.check_fields(body, [('role', True, False, v.enum('editor', 'viewer'))]))
        if target['user_id'] == board['owner_id']:
            self.fail(409, 'owner_immutable')
        if target['role'] != body['role']:
            self.db.run('UPDATE members SET role = ? WHERE board_id = ? AND user_id = ?', body['role'], board['id'],
                        target['user_id'])
            self.log(board['id'], user, 'member_updated', None, {'user_id': target['user_id'], 'role': body['role'],
                                                                  'previous_role': target['role']})
        return 200, {}, {'user_id': target['user_id'], 'username': target['username'], 'role': body['role']}

    # ------------------------------------------------------------ columns
    def column_access(self, board, column_id):
        row = self.db.one('SELECT * FROM columns WHERE id = ? AND board_id = ?', column_id, board['id'])
        if row is None:
            self.fail(404, 'not_found')
        return row

    def duplicate_name(self, board_id, name, exclude=None):
        for row in self.db.all('SELECT id, name FROM columns WHERE board_id = ?', board_id):
            if row['id'] != exclude and row['name'].casefold() == name.casefold():
                self.fail(409, 'duplicate_column_name')

    def columns(self, method, headers, query, raw, ids):
        user, _ = self.authenticate(headers)
        board = self.board_access(user, ids[0])
        self.need(board, 'owner')
        body = self.parse_body(raw)
        order = self.column_order(board['id'])
        self.require_valid(v.check_fields(body, [('name', True, False, v.string(1, 30)),
                                                 ('wip_limit', False, True, v.integer(1, 1000)),
                                                 ('position', False, False, v.integer(0, len(order)))]))
        self.duplicate_name(board['id'], body['name'])
        cursor = self.db.run('INSERT INTO columns (board_id, name, wip_limit, position) VALUES (?,?,?,?)',
                             board['id'], body['name'], body.get('wip_limit'), len(order))
        order.insert(body.get('position', len(order)), cursor.lastrowid)
        self.write_column_order(order)
        self.log(board['id'], user, 'column_created', None, {'column_id': cursor.lastrowid, 'name': body['name']})
        return 201, {}, self.column_view(self.db.one('SELECT * FROM columns WHERE id = ?', cursor.lastrowid))

    def column(self, method, headers, query, raw, ids):
        user, _ = self.authenticate(headers)
        board = self.board_access(user, ids[0])
        column = self.column_access(board, ids[1])
        self.need(board, 'owner')
        order = self.column_order(board['id'])
        if method == 'DELETE':
            if self.db.one('SELECT 1 FROM cards WHERE column_id = ?', column['id']):
                self.fail(409, 'column_not_empty')
            self.db.run('DELETE FROM columns WHERE id = ?', column['id'])
            order.remove(column['id'])
            self.write_column_order(order)
            self.log(board['id'], user, 'column_deleted', None, {'column_id': column['id'], 'name': column['name']})
            return 204, {}, None
        body = self.parse_body(raw)
        self.require_valid(v.check_fields(body, [('name', False, False, v.string(1, 30)),
                                                 ('wip_limit', False, True, v.integer(1, 1000)),
                                                 ('position', False, False, v.integer(0, len(order) - 1))]))
        count = len(self.card_order(column['id']))
        if 'name' in body:
            self.duplicate_name(board['id'], body['name'], column['id'])
        if body.get('wip_limit') is not None and body['wip_limit'] < count:
            self.fail(409, 'wip_limit_below_count', column_id=column['id'], wip_limit=body['wip_limit'], count=count)
        changed = []
        if 'name' in body and body['name'] != column['name']:
            self.db.run('UPDATE columns SET name = ? WHERE id = ?', body['name'], column['id'])
            changed.append('name')
        if 'wip_limit' in body and body['wip_limit'] != column['wip_limit']:
            self.db.run('UPDATE columns SET wip_limit = ? WHERE id = ?', body['wip_limit'], column['id'])
            changed.append('wip_limit')
        if 'position' in body and body['position'] != order.index(column['id']):
            order.remove(column['id'])
            order.insert(body['position'], column['id'])
            self.write_column_order(order)
            changed.append('position')
        if changed:
            self.log(board['id'], user, 'column_updated', None, {'column_id': column['id'], 'fields': sorted(changed)})
        return 200, {}, self.column_view(self.db.one('SELECT * FROM columns WHERE id = ?', column['id']))

    # ------------------------------------------------------------ cards
    @staticmethod
    def matches(header, row):
        return any(tag.strip() in ('*', '"%d"' % row['version']) for tag in header.split(','))

    def card_spec(self, board, required):
        members = {r['user_id'] for r in self.db.all('SELECT user_id FROM members WHERE board_id = ?', board['id'])}

        def assignee(value):
            if not v.is_int(value):
                return 'wrong_type'
            return None if value in members else 'invalid_value'
        return [('title', required, False, v.string(1, 100)), ('description', False, False, v.string(0, 1000)),
                ('labels', False, False, v.labels), ('assignee_id', False, True, assignee),
                ('due_date', False, True, v.date)]

    def check_wip(self, column, count):
        if column['wip_limit'] is not None and count >= column['wip_limit']:
            self.fail(409, 'wip_limit_reached', column_id=column['id'], wip_limit=column['wip_limit'], count=count)

    def column_cards(self, method, headers, query, raw, ids):
        user, _ = self.authenticate(headers)
        board = self.board_access(user, ids[0])
        column = self.column_access(board, ids[1])
        self.need(board, 'owner', 'editor')
        body = self.parse_body(raw)
        order = self.card_order(column['id'])
        self.require_valid(v.check_fields(body, self.card_spec(board, True)
                                          + [('position', False, False, v.integer(0, len(order)))]))
        self.check_wip(column, len(order))
        now = iso(self.now)
        cursor = self.db.run('INSERT INTO cards (board_id, column_id, position, title, description, labels, '
                             'assignee_id, due_date, created_by, created_at, updated_at, version) '
                             'VALUES (?,?,?,?,?,?,?,?,?,?,?,1)', board['id'], column['id'], len(order), body['title'],
                             body.get('description', ''), json.dumps(body.get('labels', [])),
                             body.get('assignee_id'), body.get('due_date'), user, now, now)
        order.insert(body.get('position', len(order)), cursor.lastrowid)
        self.write_card_order(column['id'], order)
        self.log(board['id'], user, 'card_created', cursor.lastrowid, {'title': body['title'], 'column_id': column['id']})
        row = self.db.one('SELECT * FROM cards WHERE id = ?', cursor.lastrowid)
        return 201, {'ETag': self.etag(row), 'Location': '/cards/%d' % row['id']}, self.card_view(row)

    def card_access(self, user, card_id):
        row = self.db.one('SELECT * FROM cards WHERE id = ?', card_id)
        if row is None:
            self.fail(404, 'not_found')
        return row, self.board_access(user, row['board_id'])

    def preconditions(self, headers, card):
        if 'if-match' not in headers:
            self.fail(428, 'precondition_required')
        if not self.matches(headers['if-match'], card):
            self.fail(412, 'precondition_failed', {'ETag': self.etag(card)})

    def card(self, method, headers, query, raw, ids):
        user, _ = self.authenticate(headers)
        card, board = self.card_access(user, ids[0])
        if method == 'GET':
            if 'if-none-match' in headers and self.matches(headers['if-none-match'], card):
                return 304, {'ETag': self.etag(card)}, None
            return 200, {'ETag': self.etag(card)}, self.card_view(card)
        self.need(board, 'owner', 'editor')
        self.preconditions(headers, card)
        if method == 'DELETE':
            order = self.card_order(card['column_id'])
            order.remove(card['id'])
            self.db.run('DELETE FROM cards WHERE id = ?', card['id'])
            self.write_card_order(card['column_id'], order)
            self.log(board['id'], user, 'card_deleted', card['id'], {'title': card['title']})
            return 204, {}, None
        body = self.parse_body(raw)
        self.require_valid(v.check_fields(body, self.card_spec(board, False)))
        current = self.card_view(card)
        changed = sorted(name for name in body if body[name] != current[name])
        if changed:
            for name in changed:
                value = json.dumps(body[name]) if name == 'labels' else body[name]
                self.db.run('UPDATE cards SET %s = ? WHERE id = ?' % name, value, card['id'])
            self.db.run('UPDATE cards SET version = version + 1, updated_at = ? WHERE id = ?', iso(self.now), card['id'])
            self.log(board['id'], user, 'card_updated', card['id'], {'fields': changed})
        row = self.db.one('SELECT * FROM cards WHERE id = ?', card['id'])
        return 200, {'ETag': self.etag(row)}, self.card_view(row)

    def card_move(self, method, headers, query, raw, ids):
        user, _ = self.authenticate(headers)
        card, board = self.card_access(user, ids[0])
        self.need(board, 'owner', 'editor')
        self.preconditions(headers, card)
        body = self.parse_body(raw)
        target = None
        if v.is_int(body.get('column_id')):
            target = self.db.one('SELECT * FROM columns WHERE id = ? AND board_id = ?', body['column_id'], board['id'])

        def column_check(value):
            if not v.is_int(value):
                return 'wrong_type'
            return None if target is not None else 'invalid_value'

        same = target is not None and target['id'] == card['column_id']
        target_order = self.card_order(target['id']) if target is not None else []
        high = len(target_order) - (1 if same else 0) if target is not None else 10 ** 9
        self.require_valid(v.check_fields(body, [('column_id', True, False, column_check),
                                                 ('position', False, False, v.integer(0, high))]))
        position = body.get('position', high)
        old_position = card['position']
        if not same:
            self.check_wip(target, len(target_order))
        if same and position == old_position:
            return 200, {'ETag': self.etag(card)}, self.card_view(card)
        source_order = self.card_order(card['column_id'])
        source_order.remove(card['id'])
        if same:
            source_order.insert(position, card['id'])
            self.write_card_order(target['id'], source_order)
        else:
            self.write_card_order(card['column_id'], source_order)
            target_order.insert(position, card['id'])
            self.write_card_order(target['id'], target_order)
        self.db.run('UPDATE cards SET version = version + 1, updated_at = ? WHERE id = ?', iso(self.now), card['id'])
        self.log(board['id'], user, 'card_moved', card['id'],
                 {'from_column_id': card['column_id'], 'to_column_id': target['id'], 'from_position': old_position,
                  'to_position': position})
        row = self.db.one('SELECT * FROM cards WHERE id = ?', card['id'])
        return 200, {'ETag': self.etag(row)}, self.card_view(row)

    def cards(self, method, headers, query, raw, ids):
        user, _ = self.authenticate(headers)
        board = self.board_access(user, ids[0])
        cursor = self.cursor(query)
        problems = []
        limit, code = self.int_param(query, 'limit', 1, 100)
        if code:
            problems.append({'field': 'limit', 'code': code})
        column_id, code = self.int_param(query, 'column_id')
        if code:
            problems.append({'field': 'column_id', 'code': code})
        assignee = None
        if query.get('assignee_id') != 'none':
            assignee, code = self.int_param(query, 'assignee_id')
            if code:
                problems.append({'field': 'assignee_id', 'code': code})
        self.require_valid(problems)
        items = [self.card_view(r) for r in self.db.all('SELECT * FROM cards WHERE board_id = ?', board['id'])]
        if column_id is not None:
            items = [c for c in items if c['column_id'] == column_id]
        if query.get('q'):
            needle = query['q'].casefold()
            items = [c for c in items if needle in c['title'].casefold() or needle in c['description'].casefold()]
        if query.get('assignee_id') == 'none':
            items = [c for c in items if c['assignee_id'] is None]
        elif assignee is not None:
            items = [c for c in items if c['assignee_id'] == assignee]
        if 'label' in query:
            items = [c for c in items if query['label'] in c['labels']]
        chunk, nxt = self.paginate(items, limit, cursor, False)
        return 200, {}, {'items': chunk, 'next_cursor': nxt, 'total': len(items)}

    def activity(self, method, headers, query, raw, ids):
        user, _ = self.authenticate(headers)
        board = self.board_access(user, ids[0])
        cursor = self.cursor(query)
        problems = []
        limit, code = self.int_param(query, 'limit', 1, 100)
        if code:
            problems.append({'field': 'limit', 'code': code})
        if 'action' in query and query['action'] not in ACTIONS:
            problems.append({'field': 'action', 'code': 'invalid_value'})
        card_id, code = self.int_param(query, 'card_id')
        if code:
            problems.append({'field': 'card_id', 'code': code})
        self.require_valid(problems)
        items = [{'id': r['id'], 'at': r['at'], 'actor_id': r['actor_id'], 'action': r['action'],
                  'card_id': r['card_id'], 'details': json.loads(r['details'])}
                 for r in self.db.all('SELECT * FROM activity WHERE board_id = ?', board['id'])]
        if 'action' in query:
            items = [a for a in items if a['action'] == query['action']]
        if card_id is not None:
            items = [a for a in items if a['card_id'] == card_id]
        chunk, nxt = self.paginate(items, limit, cursor, True)
        return 200, {}, {'items': chunk, 'next_cursor': nxt}
