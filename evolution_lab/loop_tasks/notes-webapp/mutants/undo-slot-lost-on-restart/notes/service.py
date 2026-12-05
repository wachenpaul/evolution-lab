"""Notes storage and API logic."""
import calendar
import json
import os
import re
import sqlite3
import threading
import time

from .markdown import render

UNDO_SECONDS = 10
TAG = re.compile(r'[a-z0-9][a-z0-9-]{0,19}')


class ApiError(Exception):
    def __init__(self, status, code, headers=None, **extra):
        super().__init__(code)
        self.status, self.code, self.headers, self.extra = status, code, headers or {}, extra

    def payload(self):
        return {'error': {'code': self.code, 'message': self.code.replace('_', ' '), **self.extra}}


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def to_epoch(text):
    return calendar.timegm(time.strptime(text, '%Y-%m-%dT%H:%M:%SZ'))


def to_iso(epoch):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(epoch))


def normalize_tag(value):
    return value.strip().lower()


def search_terms(q):
    terms, i = [], 0
    while i < len(q):
        if q[i].isspace():
            i += 1
            continue
        negate = False
        if q[i] == '-' and i + 1 < len(q) and not q[i + 1].isspace():
            negate = True
            i += 1
        if q[i] == '"':
            j = q.find('"', i + 1)
            if j == -1:
                text, i = q[i + 1:], len(q)
            else:
                text, i = q[i + 1:j], j + 1
            quoted = True
        else:
            j = i
            while j < len(q) and not q[j].isspace():
                j += 1
            text, i, quoted = q[i:j], j, False
        if text:
            terms.append((negate, quoted, text))
    return terms


def matches(note, terms):
    for negate, quoted, text in terms:
        if not quoted and text.startswith('#') and len(text) > 1:
            hit = normalize_tag(text[1:]) in note['tags']
        else:
            needle = text.casefold()
            hit = needle in note['title'].casefold() or needle in note['body'].casefold()
        if hit == negate:
            return False
    return True


class Store:
    def __init__(self, data_dir, now):
        os.makedirs(data_dir, exist_ok=True)
        self.db = sqlite3.connect(os.path.join(data_dir, 'notes.sqlite3'), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, body TEXT NOT NULL,
              tags TEXT NOT NULL, pinned INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0,
              version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
              deleted INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        self.lock = threading.RLock()
        self.test_mode = now is not None
        self.frozen = to_epoch(now) if now else None
        self.db.execute("DELETE FROM meta WHERE key = 'undo'")

    def clock(self):
        return self.frozen if self.test_mode else int(time.time())

    def view(self, row):
        return {'id': row['id'], 'title': row['title'], 'body': row['body'], 'html': render(row['body']),
                'tags': json.loads(row['tags']), 'pinned': bool(row['pinned']), 'archived': bool(row['archived']),
                'version': row['version'], 'created_at': row['created_at'], 'updated_at': row['updated_at']}

    # -------------------------------------------------------------- helpers
    def fail(self, status, code, **extra):
        raise ApiError(status, code, **extra)

    def body(self, raw):
        try:
            value = json.loads(raw.decode('utf-8')) if raw else None
        except (ValueError, UnicodeDecodeError):
            value = None
        if not isinstance(value, dict):
            self.fail(400, 'invalid_json')
        return value

    def check(self, body, spec):
        """spec: list of (name, required, checker returning an error code or None)."""
        problems = []
        for name, required, checker in spec:
            if name not in body or (body[name] is None and required):
                if required:
                    problems.append({'field': name, 'code': 'required'})
                continue
            code = 'wrong_type' if body[name] is None else checker(body[name])
            if code:
                problems.append({'field': name, 'code': code})
        known = {item[0] for item in spec}
        problems.extend({'field': name, 'code': 'unknown_field'} for name in sorted(set(body) - known))
        if problems:
            self.fail(422, 'validation_failed', fields=problems)

    @staticmethod
    def text(limit):
        def check(value):
            if not isinstance(value, str):
                return 'wrong_type'
            return 'too_long' if len(value) > limit else None
        return check

    @staticmethod
    def tags_check(value):
        if not isinstance(value, list):
            return 'wrong_type'
        if len(value) > 10:
            return 'too_long'
        for item in value:
            if not isinstance(item, str) or not TAG.fullmatch(normalize_tag(item)):
                return 'invalid_value'
        return None

    @staticmethod
    def flag(value):
        return None if isinstance(value, bool) else 'wrong_type'

    @staticmethod
    def version(value):
        return None if is_int(value) else 'wrong_type'

    def live(self, note_id):
        row = self.db.execute('SELECT * FROM notes WHERE id = ? AND deleted = 0', (min(note_id, 2 ** 63 - 1),)).fetchone()
        if row is None:
            self.fail(404, 'not_found')
        return row

    # -------------------------------------------------------------- notes
    def list_notes(self, query):
        archived = query.get('archived', '0')
        if archived not in ('0', '1', 'all'):
            self.fail(422, 'validation_failed', fields=[{'field': 'archived', 'code': 'invalid_value'}])
        notes = [self.view(r) for r in self.db.execute('SELECT * FROM notes WHERE deleted = 0').fetchall()]
        if archived != 'all':
            notes = [n for n in notes if n['archived'] == (archived == '1')]
        if 'tag' in query:
            wanted = normalize_tag(query['tag'])
            notes = [n for n in notes if wanted in n['tags']]
        terms = search_terms(query.get('q', ''))
        notes = [n for n in notes if matches(n, terms)]
        notes.sort(key=lambda n: (not n['pinned'], [-ord(c) for c in n['updated_at']], -n['id']))
        return 200, {}, {'items': notes}

    def create(self, raw):
        body = self.body(raw)
        self.check(body, [('title', False, self.text(100)), ('body', False, self.text(20000)),
                          ('tags', False, self.tags_check)])
        now = to_iso(self.clock())
        tags = sorted({normalize_tag(t) for t in body.get('tags', [])})
        cursor = self.db.execute('INSERT INTO notes (title, body, tags, version, created_at, updated_at) '
                                 'VALUES (?,?,?,?,?,?)', (body.get('title', ''), body.get('body', ''), json.dumps(tags),
                                                          1, now, now))
        return 201, {}, self.view(self.db.execute('SELECT * FROM notes WHERE id = ?', (cursor.lastrowid,)).fetchone())

    def replace(self, note_id, raw):
        row = self.live(note_id)
        body = self.body(raw)
        self.check(body, [('title', False, self.text(100)), ('body', False, self.text(20000)),
                          ('tags', False, self.tags_check), ('version', True, self.version)])
        if body['version'] != row['version']:
            self.fail(409, 'version_conflict', current=self.view(row))
        tags = sorted({normalize_tag(t) for t in body['tags']}) if 'tags' in body else json.loads(row['tags'])
        self.db.execute('UPDATE notes SET title = ?, body = ?, tags = ?, version = version + 1, updated_at = ? WHERE id = ?',
                        (body.get('title', row['title']), body.get('body', row['body']), json.dumps(tags),
                         to_iso(self.clock()), row['id']))
        return 200, {}, self.view(self.db.execute('SELECT * FROM notes WHERE id = ?', (row['id'],)).fetchone())

    def patch(self, note_id, raw):
        row = self.live(note_id)
        body = self.body(raw)
        self.check(body, [('pinned', False, self.flag), ('archived', False, self.flag),
                          ('version', False, self.version)])
        if 'version' in body and body['version'] != row['version']:
            self.fail(409, 'version_conflict', current=self.view(row))
        pinned, archived = body.get('pinned', bool(row['pinned'])), body.get('archived', bool(row['archived']))
        if pinned != bool(row['pinned']) or archived != bool(row['archived']):
            self.db.execute('UPDATE notes SET pinned = ?, archived = ?, version = version + 1 WHERE id = ?',
                            (int(pinned), int(archived), row['id']))
        return 200, {}, self.view(self.db.execute('SELECT * FROM notes WHERE id = ?', (row['id'],)).fetchone())

    def delete(self, note_id):
        row = self.live(note_id)
        now = self.clock()
        self.db.execute('UPDATE notes SET deleted = 1 WHERE id = ?', (row['id'],))
        self.db.execute("INSERT OR REPLACE INTO meta VALUES ('undo', ?)", (json.dumps([row['id'], now]),))
        return 200, {}, {'id': row['id'], 'undo_until': to_iso(now + UNDO_SECONDS)}

    def restore(self, note_id):
        row = self.db.execute('SELECT * FROM notes WHERE id = ? AND deleted = 1', (min(note_id, 2 ** 63 - 1),)).fetchone()
        if row is None:
            self.fail(404, 'not_found')
        slot = self.db.execute("SELECT value FROM meta WHERE key = 'undo'").fetchone()
        undo = json.loads(slot['value']) if slot else None
        if not undo or undo[0] != row['id'] or self.clock() - undo[1] >= UNDO_SECONDS:
            self.fail(410, 'undo_expired')
        self.db.execute('UPDATE notes SET deleted = 0 WHERE id = ?', (row['id'],))
        self.db.execute("DELETE FROM meta WHERE key = 'undo'")
        return 200, {}, self.view(self.db.execute('SELECT * FROM notes WHERE id = ?', (row['id'],)).fetchone())

    def get(self, note_id):
        return 200, {}, self.view(self.live(note_id))

    # -------------------------------------------------------------- other endpoints
    def tags(self, query):
        counts = {}
        for row in self.db.execute('SELECT tags FROM notes WHERE deleted = 0').fetchall():
            for tag in json.loads(row['tags']):
                counts[tag] = counts.get(tag, 0) + 1
        prefix = query.get('prefix', '').strip().lower()
        items = sorted(((t, c) for t, c in counts.items() if t.startswith(prefix)), key=lambda x: (-x[1], x[0]))[:8]
        return 200, {}, {'items': [{'tag': t, 'count': c} for t, c in items]}

    def render(self, raw):
        body = self.body(raw)
        self.check(body, [('markdown', True, self.text(20000))])
        return 200, {}, {'html': render(body['markdown'])}

    def set_clock(self, raw):
        if not self.test_mode:
            self.fail(404, 'not_found')
        body = self.body(raw)
        self.check(body, [('now', True, lambda v: ('wrong_type' if not isinstance(v, str) else
                                                    None if re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', v) and self._valid_time(v)
                                                    else 'invalid_value'))])
        self.frozen = to_epoch(body['now'])
        return 200, {}, {'now': body['now']}

    @staticmethod
    def _valid_time(text):
        try:
            to_epoch(text)
            return True
        except ValueError:
            return False
