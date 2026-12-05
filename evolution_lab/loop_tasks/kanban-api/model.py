"""Trusted pure-Python model of the kanban API specification (used by check.py).

Written independently of the reference application: plain dictionaries, no SQL.
"""
import calendar
import re
import time
import urllib.parse

TOKEN_TTL = 3600
ACTIONS = ('board_renamed', 'column_created', 'column_updated', 'column_deleted', 'card_created', 'card_updated',
           'card_moved', 'card_deleted', 'member_added', 'member_updated', 'member_removed')
ROUTES = [  # (template regex, name, methods)
    (r'/register', 'register', ('POST',)),
    (r'/login', 'login', ('POST',)),
    (r'/logout', 'logout', ('POST',)),
    (r'/me', 'me', ('GET',)),
    (r'/boards', 'boards', ('GET', 'POST')),
    (r'/boards/(\d+)', 'board', ('GET', 'PATCH', 'DELETE')),
    (r'/boards/(\d+)/members', 'members', ('GET', 'POST')),
    (r'/boards/(\d+)/members/(\d+)', 'member', ('PATCH', 'DELETE')),
    (r'/boards/(\d+)/columns', 'columns', ('POST',)),
    (r'/boards/(\d+)/columns/(\d+)', 'column', ('PATCH', 'DELETE')),
    (r'/boards/(\d+)/columns/(\d+)/cards', 'column_cards', ('POST',)),
    (r'/boards/(\d+)/cards', 'cards', ('GET',)),
    (r'/boards/(\d+)/activity', 'activity', ('GET',)),
    (r'/cards/(\d+)', 'card', ('GET', 'PATCH', 'DELETE')),
    (r'/cards/(\d+)/move', 'card_move', ('POST',)),
]
ID = r'(0|[1-9][0-9]*)'


def iso_to_epoch(text):
    return calendar.timegm(time.strptime(text, '%Y-%m-%dT%H:%M:%SZ'))


def epoch_to_iso(value):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(value))


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def valid_date(text):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
        return False
    year, month, day = int(text[:4]), int(text[5:7]), int(text[8:])
    return 1 <= year and 1 <= month <= 12 and 1 <= day <= calendar.monthrange(year, month)[1]


class Fail(Exception):
    def __init__(self, status, code, headers=None, **extra):
        self.status, self.code, self.headers, self.extra = status, code, headers or {}, extra


def error(status, code, headers=None, **extra):
    return status, headers or {}, {'error': {'code': code, 'message': code.replace('_', ' '), **extra}}


def check_str(low, high):
    def check(value):
        if not isinstance(value, str):
            return 'wrong_type'
        return 'too_short' if len(value) < low else 'too_long' if len(value) > high else None
    return check


def check_int(low, high):
    def check(value):
        if not is_int(value):
            return 'wrong_type'
        return 'out_of_range' if value < low or value > high else None
    return check


def check_labels(value):
    if not isinstance(value, list):
        return 'wrong_type'
    if len(value) > 5:
        return 'too_long'
    if any(not isinstance(item, str) or not 1 <= len(item) <= 20 for item in value) or len(set(value)) != len(value):
        return 'invalid_value'
    return None


def check_date(value):
    if not isinstance(value, str):
        return 'wrong_type'
    return None if valid_date(value) else 'invalid_value'


def check_enum(*allowed):
    def check(value):
        if not isinstance(value, str):
            return 'wrong_type'
        return None if value in allowed else 'invalid_value'
    return check


def validate(body, spec):
    """spec: list of (name, required, nullable, checker). Returns the list of field errors."""
    problems = []
    for name, required, nullable, checker in spec:
        if name not in body or (body[name] is None and required):
            if required:
                problems.append({'field': name, 'code': 'required'})
            continue
        if body[name] is None:
            if not nullable:
                problems.append({'field': name, 'code': 'wrong_type'})
            continue
        code = checker(body[name])
        if code:
            problems.append({'field': name, 'code': code})
    known = {item[0] for item in spec}
    problems.extend({'field': name, 'code': 'unknown_field'} for name in sorted(body) if name not in known)
    return problems


def parse_cursor(text):
    if text is None:
        return None
    if not re.fullmatch(r'c(0|[1-9][0-9]*)', text):
        raise Fail(400, 'invalid_cursor')
    return int(text[1:])


def parse_query_int(query, name, low=None, high=None):
    """Returns (value, code) for an optional integer query parameter."""
    if name not in query:
        return None, None
    text = query[name]
    if not re.fullmatch(r'-?(0|[1-9][0-9]*)', text):
        return None, 'wrong_type'
    value = int(text)
    if (low is not None and value < low) or (high is not None and value > high):
        return value, 'out_of_range'
    return value, None


class Model:
    def __init__(self):
        self.users, self.tokens, self.boards, self.columns, self.cards, self.activity = {}, {}, {}, {}, {}, []
        self.next = {'user': 1, 'board': 1, 'column': 1, 'card': 1, 'activity': 1, 'token': 1}
        self.now = 0

    # ---------------------------------------------------------------- plumbing
    def take(self, kind):
        value = self.next[kind]
        self.next[kind] += 1
        return value

    def handle(self, method, target, headers, raw, now):
        """headers: lower-case names. raw: request body text or None. Returns (status, headers, body)."""
        self.now = now
        path, _, query_text = target.partition('?')
        query = {}
        for key, value in urllib.parse.parse_qsl(query_text, keep_blank_values=True):
            query.setdefault(key, value)
        for pattern, name, methods in ROUTES:
            match = re.fullmatch(pattern.replace(r'(\d+)', ID), path)
            if match:
                break
        else:
            return error(404, 'not_found')
        if method not in methods:
            return error(405, 'method_not_allowed', {'Allow': ', '.join(sorted(methods))})
        try:
            return getattr(self, 'do_' + name)(method, [int(x) for x in match.groups()], query, headers, raw)
        except Fail as failure:
            return error(failure.status, failure.code, failure.headers, **failure.extra)

    def body(self, raw):
        import json
        try:
            value = json.loads(raw) if raw else None
        except ValueError:
            value = None
        if not isinstance(value, dict):
            raise Fail(400, 'invalid_json')
        return value

    def invalid(self, problems):
        if problems:
            raise Fail(422, 'validation_failed', fields=problems)

    def authenticate(self, headers):
        challenge = {'WWW-Authenticate': 'Bearer'}
        match = re.fullmatch(r'(?i:bearer) ([^ ]+)', headers.get('authorization', ''))
        if not match:
            raise Fail(401, 'unauthorized', challenge)
        record = self.tokens.get(match.group(1))
        if record is None:
            raise Fail(401, 'invalid_token', challenge)
        if self.now >= record['expires']:
            raise Fail(401, 'token_expired', challenge)
        return record['user'], match.group(1)

    def board_for(self, user, board_id):
        board = self.boards.get(board_id)
        if board is None or user not in board['members']:
            raise Fail(404, 'not_found')
        return board

    def log(self, board, actor, action, card_id, details):
        self.activity.append({'id': self.take('activity'), 'board_id': board['id'], 'at': epoch_to_iso(self.now),
                              'actor_id': actor, 'action': action, 'card_id': card_id, 'details': details})

    @staticmethod
    def need_role(board, user, *roles):
        if board['members'][user] not in roles:
            raise Fail(403, 'forbidden')

    def paginate(self, items, limit, cursor, descending):
        items = sorted(items, key=lambda item: item['id'], reverse=descending)
        if cursor is not None:
            items = [item for item in items if (item['id'] < cursor if descending else item['id'] > cursor)]
        size = 20 if limit is None else limit
        chunk = items[:size]
        more = len(items) > size
        return chunk, ('c%d' % chunk[-1]['id'] if more else None)

    # ---------------------------------------------------------------- views
    def card_view(self, card):
        column = self.columns[card['column_id']]
        return {'id': card['id'], 'board_id': card['board_id'], 'column_id': card['column_id'],
                'position': column['cards'].index(card['id']), 'title': card['title'],
                'description': card['description'], 'labels': list(card['labels']),
                'assignee_id': card['assignee_id'], 'due_date': card['due_date'], 'created_by': card['created_by'],
                'created_at': card['created_at'], 'updated_at': card['updated_at'], 'version': card['version']}

    def column_view(self, column, with_cards=False):
        board = self.boards[column['board_id']]
        view = {'id': column['id'], 'board_id': column['board_id'], 'name': column['name'],
                'wip_limit': column['wip_limit'], 'position': board['columns'].index(column['id']),
                'card_count': len(column['cards'])}
        if with_cards:
            view['cards'] = [self.card_view(self.cards[c]) for c in column['cards']]
        return view

    def board_view(self, board, user):
        return {'id': board['id'], 'name': board['name'], 'owner_id': board['owner_id'],
                'created_at': board['created_at'], 'role': board['members'][user]}

    def etag(self, card):
        return '"%d"' % card['version']

    # ---------------------------------------------------------------- auth
    def do_register(self, method, ids, query, headers, raw):
        body = self.body(raw)
        self.invalid(validate(body, [('username', True, False, self._username_check),
                                     ('password', True, False, check_str(8, 64))]))
        if any(u['username'] == body['username'] for u in self.users.values()):
            raise Fail(409, 'username_taken')
        user = {'id': self.take('user'), 'username': body['username'], 'password': body['password']}
        self.users[user['id']] = user
        return 201, {}, {'id': user['id'], 'username': user['username']}

    @staticmethod
    def _username_check(value):
        code = check_str(3, 20)(value)
        if code:
            return code
        return None if re.fullmatch(r'[a-z0-9_]+', value) else 'invalid_value'

    def do_login(self, method, ids, query, headers, raw):
        body = self.body(raw)
        self.invalid(validate(body, [('username', True, False, check_str(0, 10 ** 6)),
                                     ('password', True, False, check_str(0, 10 ** 6))]))
        user = next((u for u in self.users.values() if u['username'] == body['username']), None)
        if user is None or user['password'] != body['password']:
            raise Fail(401, 'invalid_credentials', {'WWW-Authenticate': 'Bearer'})
        token = 'T%d' % self.take('token')
        self.tokens[token] = {'user': user['id'], 'expires': self.now + TOKEN_TTL}
        return 200, {}, {'token': token, 'expires_at': epoch_to_iso(self.now + TOKEN_TTL)}

    def do_logout(self, method, ids, query, headers, raw):
        _, token = self.authenticate(headers)
        del self.tokens[token]
        return 204, {}, None

    def do_me(self, method, ids, query, headers, raw):
        user, _ = self.authenticate(headers)
        return 200, {}, {'id': user, 'username': self.users[user]['username']}

    # ---------------------------------------------------------------- boards
    def do_boards(self, method, ids, query, headers, raw):
        user, _ = self.authenticate(headers)
        if method == 'POST':
            body = self.body(raw)
            self.invalid(validate(body, [('name', True, False, check_str(1, 50))]))
            board = {'id': self.take('board'), 'name': body['name'], 'owner_id': user,
                     'created_at': epoch_to_iso(self.now), 'members': {user: 'owner'}, 'columns': []}
            self.boards[board['id']] = board
            return 201, {'Location': '/boards/%d' % board['id']}, self.board_view(board, user)
        cursor = parse_cursor(query.get('cursor'))
        limit, code = parse_query_int(query, 'limit', 1, 100)
        self.invalid([{'field': 'limit', 'code': code}] if code else [])
        mine = [self.board_view(b, user) for b in self.boards.values() if user in b['members']]
        chunk, nxt = self.paginate(mine, limit, cursor, False)
        return 200, {}, {'items': chunk, 'next_cursor': nxt}

    def do_board(self, method, ids, query, headers, raw):
        user, _ = self.authenticate(headers)
        board = self.board_for(user, ids[0])
        if method == 'GET':
            view = self.board_view(board, user)
            view['columns'] = [self.column_view(self.columns[c], True) for c in board['columns']]
            return 200, {}, view
        self.need_role(board, user, 'owner')
        if method == 'DELETE':
            for cid in board['columns']:
                for card in self.columns[cid]['cards']:
                    del self.cards[card]
                del self.columns[cid]
            del self.boards[board['id']]
            self.activity = [a for a in self.activity if a['board_id'] != board['id']]
            return 204, {}, None
        body = self.body(raw)
        self.invalid(validate(body, [('name', False, False, check_str(1, 50))]))
        if 'name' in body and body['name'] != board['name']:
            board['name'] = body['name']
            self.log(board, user, 'board_renamed', None, {'name': body['name']})
        return 200, {}, self.board_view(board, user)

    # ---------------------------------------------------------------- members
    def do_members(self, method, ids, query, headers, raw):
        user, _ = self.authenticate(headers)
        board = self.board_for(user, ids[0])
        if method == 'GET':
            items = [{'user_id': u, 'username': self.users[u]['username'], 'role': r}
                     for u, r in sorted(board['members'].items())]
            return 200, {}, {'items': items}
        self.need_role(board, user, 'owner')
        body = self.body(raw)
        self.invalid(validate(body, [('username', True, False, check_str(0, 10 ** 6)),
                                     ('role', True, False, check_enum('editor', 'viewer'))]))
        target = next((u for u in self.users.values() if u['username'] == body['username']), None)
        if target is None:
            raise Fail(404, 'user_not_found')
        if target['id'] in board['members']:
            raise Fail(409, 'already_member')
        board['members'][target['id']] = body['role']
        self.log(board, user, 'member_added', None, {'user_id': target['id'], 'role': body['role']})
        return 201, {}, {'user_id': target['id'], 'username': target['username'], 'role': body['role']}

    def do_member(self, method, ids, query, headers, raw):
        user, _ = self.authenticate(headers)
        board = self.board_for(user, ids[0])
        target = ids[1]
        if target not in board['members']:
            raise Fail(404, 'not_found')
        if method == 'DELETE':
            if user != target:
                self.need_role(board, user, 'owner')
            if target == board['owner_id']:
                raise Fail(409, 'owner_immutable')
            role = board['members'].pop(target)
            freed = []
            for card in sorted(self.cards.values(), key=lambda c: c['id']):
                if card['board_id'] == board['id'] and card['assignee_id'] == target:
                    card['assignee_id'] = None
                    card['version'] += 1
                    card['updated_at'] = epoch_to_iso(self.now)
                    freed.append(card['id'])
            self.log(board, user, 'member_removed', None, {'user_id': target, 'role': role, 'unassigned_card_ids': freed})
            return 204, {}, None
        self.need_role(board, user, 'owner')
        body = self.body(raw)
        self.invalid(validate(body, [('role', True, False, check_enum('editor', 'viewer'))]))
        if target == board['owner_id']:
            raise Fail(409, 'owner_immutable')
        previous = board['members'][target]
        if previous != body['role']:
            board['members'][target] = body['role']
            self.log(board, user, 'member_updated', None,
                     {'user_id': target, 'role': body['role'], 'previous_role': previous})
        return 200, {}, {'user_id': target, 'username': self.users[target]['username'], 'role': body['role']}

    # ---------------------------------------------------------------- columns
    def do_columns(self, method, ids, query, headers, raw):
        user, _ = self.authenticate(headers)
        board = self.board_for(user, ids[0])
        self.need_role(board, user, 'owner')
        body = self.body(raw)
        self.invalid(validate(body, [('name', True, False, check_str(1, 30)),
                                     ('wip_limit', False, True, check_int(1, 1000)),
                                     ('position', False, False, check_int(0, len(board['columns'])))]))
        if any(self.columns[c]['name'].casefold() == body['name'].casefold() for c in board['columns']):
            raise Fail(409, 'duplicate_column_name')
        column = {'id': self.take('column'), 'board_id': board['id'], 'name': body['name'],
                  'wip_limit': body.get('wip_limit'), 'cards': []}
        self.columns[column['id']] = column
        board['columns'].insert(body.get('position', len(board['columns'])), column['id'])
        self.log(board, user, 'column_created', None, {'column_id': column['id'], 'name': column['name']})
        return 201, {}, self.column_view(column)

    def do_column(self, method, ids, query, headers, raw):
        user, _ = self.authenticate(headers)
        board = self.board_for(user, ids[0])
        if ids[1] not in board['columns']:
            raise Fail(404, 'not_found')
        column = self.columns[ids[1]]
        self.need_role(board, user, 'owner')
        if method == 'DELETE':
            if column['cards']:
                raise Fail(409, 'column_not_empty')
            board['columns'].remove(column['id'])
            del self.columns[column['id']]
            self.log(board, user, 'column_deleted', None, {'column_id': column['id'], 'name': column['name']})
            return 204, {}, None
        body = self.body(raw)
        self.invalid(validate(body, [('name', False, False, check_str(1, 30)),
                                     ('wip_limit', False, True, check_int(1, 1000)),
                                     ('position', False, False, check_int(0, len(board['columns']) - 1))]))
        if 'name' in body and any(c != column['id'] and self.columns[c]['name'].casefold() == body['name'].casefold()
                                  for c in board['columns']):
            raise Fail(409, 'duplicate_column_name')
        if body.get('wip_limit') is not None and body['wip_limit'] < len(column['cards']):
            raise Fail(409, 'wip_limit_below_count', column_id=column['id'], wip_limit=body['wip_limit'],
                       count=len(column['cards']))
        changed = []
        if 'name' in body and body['name'] != column['name']:
            column['name'] = body['name']
            changed.append('name')
        if 'wip_limit' in body and body['wip_limit'] != column['wip_limit']:
            column['wip_limit'] = body['wip_limit']
            changed.append('wip_limit')
        if 'position' in body and body['position'] != board['columns'].index(column['id']):
            board['columns'].remove(column['id'])
            board['columns'].insert(body['position'], column['id'])
            changed.append('position')
        if changed:
            self.log(board, user, 'column_updated', None, {'column_id': column['id'], 'fields': sorted(changed)})
        return 200, {}, self.column_view(column)

    # ---------------------------------------------------------------- cards
    def match_if(self, header, card):
        tags = [part.strip() for part in header.split(',')]
        return any(tag == '*' or tag == self.etag(card) for tag in tags)

    def card_fields(self, board):
        return [('title', True, False, check_str(1, 100)), ('description', False, False, check_str(0, 1000)),
                ('labels', False, False, check_labels), ('assignee_id', False, True, self._assignee_check(board)),
                ('due_date', False, True, check_date)]

    def _assignee_check(self, board):
        def check(value):
            if not is_int(value):
                return 'wrong_type'
            return None if value in board['members'] else 'invalid_value'
        return check

    def wip_check(self, column):
        if column['wip_limit'] is not None and len(column['cards']) >= column['wip_limit']:
            raise Fail(409, 'wip_limit_reached', column_id=column['id'], wip_limit=column['wip_limit'],
                       count=len(column['cards']))

    def do_column_cards(self, method, ids, query, headers, raw):
        user, _ = self.authenticate(headers)
        board = self.board_for(user, ids[0])
        if ids[1] not in board['columns']:
            raise Fail(404, 'not_found')
        column = self.columns[ids[1]]
        self.need_role(board, user, 'owner', 'editor')
        body = self.body(raw)
        spec = self.card_fields(board) + [('position', False, False, check_int(0, len(column['cards'])))]
        self.invalid(validate(body, spec))
        self.wip_check(column)
        now = epoch_to_iso(self.now)
        card = {'id': self.take('card'), 'board_id': board['id'], 'column_id': column['id'], 'title': body['title'],
                'description': body.get('description', ''), 'labels': body.get('labels', []),
                'assignee_id': body.get('assignee_id'), 'due_date': body.get('due_date'), 'created_by': user,
                'created_at': now, 'updated_at': now, 'version': 1}
        self.cards[card['id']] = card
        column['cards'].insert(body.get('position', len(column['cards'])), card['id'])
        self.log(board, user, 'card_created', card['id'], {'title': card['title'], 'column_id': column['id']})
        return 201, {'ETag': self.etag(card), 'Location': '/cards/%d' % card['id']}, self.card_view(card)

    def card_context(self, user, card_id):
        card = self.cards.get(card_id)
        if card is None:
            raise Fail(404, 'not_found')
        return card, self.board_for(user, card['board_id'])

    def preconditions(self, headers, card):
        if 'if-match' not in headers:
            raise Fail(428, 'precondition_required')
        if not self.match_if(headers['if-match'], card):
            raise Fail(412, 'precondition_failed', {'ETag': self.etag(card)})

    def do_card(self, method, ids, query, headers, raw):
        user, _ = self.authenticate(headers)
        card, board = self.card_context(user, ids[0])
        if method == 'GET':
            if 'if-none-match' in headers and self.match_if(headers['if-none-match'], card):
                return 304, {'ETag': self.etag(card)}, None
            return 200, {'ETag': self.etag(card)}, self.card_view(card)
        self.need_role(board, user, 'owner', 'editor')
        self.preconditions(headers, card)
        if method == 'DELETE':
            self.columns[card['column_id']]['cards'].remove(card['id'])
            del self.cards[card['id']]
            self.log(board, user, 'card_deleted', card['id'], {'title': card['title']})
            return 204, {}, None
        body = self.body(raw)
        spec = [(n, False, nullable, check) for n, _, nullable, check in self.card_fields(board)]
        self.invalid(validate(body, spec))
        changed = [name for name in body if body[name] != card[name]]
        if changed:
            for name in changed:
                card[name] = body[name]
            card['version'] += 1
            card['updated_at'] = epoch_to_iso(self.now)
            self.log(board, user, 'card_updated', card['id'], {'fields': sorted(changed)})
        return 200, {'ETag': self.etag(card)}, self.card_view(card)

    def do_card_move(self, method, ids, query, headers, raw):
        user, _ = self.authenticate(headers)
        card, board = self.card_context(user, ids[0])
        self.need_role(board, user, 'owner', 'editor')
        self.preconditions(headers, card)
        body = self.body(raw)
        target_id = body.get('column_id')
        target = self.columns.get(target_id) if is_int(target_id) else None

        def column_check(value):
            if not is_int(value):
                return 'wrong_type'
            return None if target is not None and target['board_id'] == board['id'] else 'invalid_value'

        same = target is not None and target['id'] == card['column_id']
        high = (len(target['cards']) - (1 if same else 0)) if target is not None else 10 ** 9
        problems = validate(body, [('column_id', True, False, column_check),
                                   ('position', False, False, check_int(0, high))])
        self.invalid(problems)
        source = self.columns[card['column_id']]
        old_position = source['cards'].index(card['id'])
        position = body.get('position', high)
        if not same:
            self.wip_check(target)
        if same and position == old_position:
            return 200, {'ETag': self.etag(card)}, self.card_view(card)
        source['cards'].remove(card['id'])
        target['cards'].insert(position, card['id'])
        card['column_id'] = target['id']
        card['version'] += 1
        card['updated_at'] = epoch_to_iso(self.now)
        self.log(board, user, 'card_moved', card['id'], {'from_column_id': source['id'], 'to_column_id': target['id'],
                                                        'from_position': old_position, 'to_position': position})
        return 200, {'ETag': self.etag(card)}, self.card_view(card)

    def do_cards(self, method, ids, query, headers, raw):
        user, _ = self.authenticate(headers)
        board = self.board_for(user, ids[0])
        cursor = parse_cursor(query.get('cursor'))
        problems = []
        limit, code = parse_query_int(query, 'limit', 1, 100)
        if code:
            problems.append({'field': 'limit', 'code': code})
        column_id, code = parse_query_int(query, 'column_id')
        if code:
            problems.append({'field': 'column_id', 'code': code})
        assignee = None
        if 'assignee_id' in query and query['assignee_id'] != 'none':
            assignee, code = parse_query_int(query, 'assignee_id')
            if code:
                problems.append({'field': 'assignee_id', 'code': code})
        self.invalid(problems)
        items = [self.card_view(c) for c in self.cards.values() if c['board_id'] == board['id']]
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

    def do_activity(self, method, ids, query, headers, raw):
        user, _ = self.authenticate(headers)
        board = self.board_for(user, ids[0])
        cursor = parse_cursor(query.get('cursor'))
        problems = []
        limit, code = parse_query_int(query, 'limit', 1, 100)
        if code:
            problems.append({'field': 'limit', 'code': code})
        if 'action' in query and query['action'] not in ACTIONS:
            problems.append({'field': 'action', 'code': 'invalid_value'})
        card_id, code = parse_query_int(query, 'card_id')
        if code:
            problems.append({'field': 'card_id', 'code': code})
        self.invalid(problems)
        items = [a for a in self.activity if a['board_id'] == board['id']]
        if 'action' in query:
            items = [a for a in items if a['action'] == query['action']]
        if card_id is not None:
            items = [a for a in items if a['card_id'] == card_id]
        chunk, nxt = self.paginate(items, limit, cursor, True)
        return 200, {}, {'items': [{k: v for k, v in a.items() if k != 'board_id'} for a in chunk],
                         'next_cursor': nxt}
