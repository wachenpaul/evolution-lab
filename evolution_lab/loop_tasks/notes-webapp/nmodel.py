"""Trusted model of the notes API and of the browser UI (independent of the reference solution)."""
import calendar
import re
import time
from html.parser import HTMLParser

import mdmodel

TAG = re.compile(r'[a-z0-9][a-z0-9-]{0,19}')
ROUTES = [(r'/api/notes', ('GET', 'POST')), (r'/api/notes/(\d+)', ('DELETE', 'GET', 'PATCH', 'PUT')),
          (r'/api/notes/(\d+)/restore', ('POST',)), (r'/api/tags', ('GET',)), (r'/api/render', ('POST',)),
          (r'/api/test/clock', ('POST',))]
ID = r'(0|[1-9][0-9]*)'


def iso(epoch):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(epoch))


def epoch(text):
    return calendar.timegm(time.strptime(text, '%Y-%m-%dT%H:%M:%SZ'))


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def attr_escape(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


class _Canon(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []

    def handle_starttag(self, tag, attrs):
        self.out.append('<' + tag + ''.join(' %s="%s"' % (k, attr_escape(v or '')) for k, v in sorted(attrs)) + '>')

    def handle_endtag(self, tag):
        self.out.append('</%s>' % tag)

    def handle_data(self, data):
        self.out.append(attr_escape(data))


def canon(html):
    parser = _Canon()
    parser.feed(html)
    parser.close()
    return ''.join(parser.out)


def search_tokens(q):
    pattern = re.compile(r'(?P<neg>-(?=\S))?(?:"(?P<phrase>[^"]*)(?:"|$)|(?P<word>\S+))')
    for match in pattern.finditer(q):
        if match.group('phrase') is not None:
            yield bool(match.group('neg')), True, match.group('phrase')
        else:
            yield bool(match.group('neg')), False, match.group('word')


class NotesModel:
    def __init__(self, now):
        self.notes, self.next_id, self.undo, self.now = {}, 1, None, epoch(now)

    def view(self, n):
        return {'id': n['id'], 'title': n['title'], 'body': n['body'], 'html': mdmodel.render(n['body']),
                'tags': list(n['tags']), 'pinned': n['pinned'], 'archived': n['archived'], 'version': n['version'],
                'created_at': n['created_at'], 'updated_at': n['updated_at']}

    @staticmethod
    def error(status, code, headers=None, **extra):
        return status, headers or {}, {'error': {'code': code, 'message': code, **extra}}

    def handle(self, method, target, raw):
        import urllib.parse
        path, _, query_text = target.partition('?')
        query = {}
        for key, value in urllib.parse.parse_qsl(query_text, keep_blank_values=True):
            query.setdefault(key, value)
        for pattern, methods in ROUTES:
            match = re.fullmatch(pattern.replace(r'(\d+)', ID), path)
            if match:
                break
        else:
            return self.error(404, 'not_found')
        if method not in methods:
            return self.error(405, 'method_not_allowed', {'Allow': ', '.join(methods)})
        ids = [int(x) for x in match.groups()]
        name = path.split('/')[2]
        if name == 'notes' and not ids:
            return self.list_notes(query) if method == 'GET' else self.create(raw)
        if name == 'notes' and path.endswith('/restore'):
            return self.restore(ids[0])
        if name == 'notes':
            return {'GET': lambda: self.get(ids[0]), 'PUT': lambda: self.put(ids[0], raw),
                    'PATCH': lambda: self.patch(ids[0], raw), 'DELETE': lambda: self.delete(ids[0])}[method]()
        if name == 'tags':
            return self.tags(query)
        if name == 'render':
            return self.render(raw)
        return self.clock(raw)

    # ---- validation
    def parse(self, raw):
        import json
        try:
            value = json.loads(raw) if raw else None
        except ValueError:
            value = None
        return value if isinstance(value, dict) else None

    def validate(self, body, spec):
        problems = []
        for name, required, checker in spec:
            if name not in body or (body[name] is None and required):
                if required:
                    problems.append({'field': name, 'code': 'required'})
            elif body[name] is None:
                problems.append({'field': name, 'code': 'wrong_type'})
            else:
                code = checker(body[name])
                if code:
                    problems.append({'field': name, 'code': code})
        known = [s[0] for s in spec]
        problems += [{'field': k, 'code': 'unknown_field'} for k in sorted(body) if k not in known]
        return problems

    @staticmethod
    def text(limit):
        return lambda v: 'wrong_type' if not isinstance(v, str) else ('too_long' if len(v) > limit else None)

    @staticmethod
    def tags_check(v):
        if not isinstance(v, list):
            return 'wrong_type'
        if len(v) > 10:
            return 'too_long'
        return 'invalid_value' if any(not isinstance(t, str) or not TAG.fullmatch(t.strip().lower()) for t in v) else None

    def checked(self, raw, spec):
        body = self.parse(raw)
        if body is None:
            return None, self.error(400, 'invalid_json')
        problems = self.validate(body, spec)
        if problems:
            return None, self.error(422, 'validation_failed', fields=problems)
        return body, None

    # ---- endpoints
    def list_notes(self, query):
        archived = query.get('archived', '0')
        if archived not in ('0', '1', 'all'):
            return self.error(422, 'validation_failed', fields=[{'field': 'archived', 'code': 'invalid_value'}])
        notes = [n for n in self.notes.values() if not n['deleted']]
        if archived != 'all':
            notes = [n for n in notes if n['archived'] == (archived == '1')]
        if 'tag' in query:
            notes = [n for n in notes if query['tag'].strip().lower() in n['tags']]
        for negate, quoted, text in search_tokens(query.get('q', '')):
            if text == '':
                continue
            if not quoted and text[0] == '#' and len(text) > 1:
                notes = [n for n in notes if (text[1:].strip().lower() in n['tags']) != negate]
            else:
                needle = text.casefold()
                notes = [n for n in notes if ((needle in n['title'].casefold() or needle in n['body'].casefold()) != negate)]
        notes.sort(key=lambda n: (n['pinned'], n['updated_at'], n['id']), reverse=True)
        return 200, {}, {'items': [self.view(n) for n in notes]}

    def create(self, raw):
        body, failure = self.checked(raw, [('title', False, self.text(100)), ('body', False, self.text(20000)),
                                           ('tags', False, self.tags_check)])
        if failure:
            return failure
        note = {'id': self.next_id, 'title': body.get('title', ''), 'body': body.get('body', ''),
                'tags': sorted({t.strip().lower() for t in body.get('tags', [])}), 'pinned': False, 'archived': False,
                'version': 1, 'created_at': iso(self.now), 'updated_at': iso(self.now), 'deleted': False}
        self.notes[note['id']] = note
        self.next_id += 1
        return 201, {}, self.view(note)

    def live(self, note_id):
        note = self.notes.get(note_id)
        return note if note and not note['deleted'] else None

    def get(self, note_id):
        note = self.live(note_id)
        return (200, {}, self.view(note)) if note else self.error(404, 'not_found')

    def put(self, note_id, raw):
        note = self.live(note_id)
        if not note:
            return self.error(404, 'not_found')
        body, failure = self.checked(raw, [('title', False, self.text(100)), ('body', False, self.text(20000)),
                                           ('tags', False, self.tags_check),
                                           ('version', True, lambda v: None if is_int(v) else 'wrong_type')])
        if failure:
            return failure
        if body['version'] != note['version']:
            return self.error(409, 'version_conflict', current=self.view(note))
        note['title'] = body.get('title', note['title'])
        note['body'] = body.get('body', note['body'])
        if 'tags' in body:
            note['tags'] = sorted({t.strip().lower() for t in body['tags']})
        note['version'] += 1
        note['updated_at'] = iso(self.now)
        return 200, {}, self.view(note)

    def patch(self, note_id, raw):
        note = self.live(note_id)
        if not note:
            return self.error(404, 'not_found')
        flag = lambda v: None if isinstance(v, bool) else 'wrong_type'  # noqa: E731
        body, failure = self.checked(raw, [('pinned', False, flag), ('archived', False, flag),
                                           ('version', False, lambda v: None if is_int(v) else 'wrong_type')])
        if failure:
            return failure
        if 'version' in body and body['version'] != note['version']:
            return self.error(409, 'version_conflict', current=self.view(note))
        changed = False
        for key in ('pinned', 'archived'):
            if key in body and body[key] != note[key]:
                note[key] = body[key]
                changed = True
        if changed:
            note['version'] += 1
        return 200, {}, self.view(note)

    def delete(self, note_id):
        note = self.live(note_id)
        if not note:
            return self.error(404, 'not_found')
        note['deleted'] = True
        self.undo = (note_id, self.now)
        return 200, {}, {'id': note_id, 'undo_until': iso(self.now + 10)}

    def restore(self, note_id):
        note = self.notes.get(note_id)
        if not note or not note['deleted']:
            return self.error(404, 'not_found')
        if self.undo is None or self.undo[0] != note_id or self.now - self.undo[1] >= 10:
            return self.error(410, 'undo_expired')
        note['deleted'] = False
        self.undo = None
        return 200, {}, self.view(note)

    def tags(self, query):
        counts = {}
        for n in self.notes.values():
            if not n['deleted']:
                for t in n['tags']:
                    counts[t] = counts.get(t, 0) + 1
        prefix = query.get('prefix', '').strip().lower()
        rows = sorted((t for t in counts if t.startswith(prefix)), key=lambda t: (-counts[t], t))[:8]
        return 200, {}, {'items': [{'tag': t, 'count': counts[t]} for t in rows]}

    def render(self, raw):
        body, failure = self.checked(raw, [('markdown', True, self.text(20000))])
        return failure or (200, {}, {'html': mdmodel.render(body['markdown'])})

    def clock(self, raw):
        def check(v):
            if not isinstance(v, str):
                return 'wrong_type'
            try:
                return None if re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', v) and epoch(v) is not None else 'invalid_value'
            except ValueError:
                return 'invalid_value'
        body, failure = self.checked(raw, [('now', True, check)])
        if failure:
            return failure
        self.now = epoch(body['now'])
        return 200, {}, {'now': body['now']}


class Tab:
    def __init__(self):
        self.query, self.archived, self.items, self.selected = '', False, [], None
        self.editor, self.toast, self.focus = None, None, None  # focus: label of the focused text control or None


class Sim:
    """Browser UI model. Each tab keeps its own (possibly stale) list; the server model is shared."""

    def __init__(self, model):
        self.model, self.tabs, self.ms = model, [], 0

    def call(self, method, path, body=None):
        import json
        return self.model.handle(method, path, json.dumps(body) if body is not None else None)

    # ---- list
    def refresh(self, tab):
        import urllib.parse
        params = {'archived': '1' if tab.archived else '0'}
        if tab.query:
            params['q'] = tab.query
        _, _, body = self.call('GET', '/api/notes?' + urllib.parse.urlencode(params))
        tab.items = body['items']
        if tab.selected is not None and all(n['id'] != tab.selected for n in tab.items):
            tab.selected = None

    def button_change(self, tab, note, changes):
        self.call('PATCH', '/api/notes/%d' % note['id'], {**changes, 'version': note['version']})
        self.refresh(tab)

    # ---- editor
    @staticmethod
    def close(tab):
        tab.editor = None
        if tab.focus in ('Title', 'Body', 'Tags'):
            tab.focus = None

    def show_editor(self, tab, note):
        if tab.editor:
            self.close(tab)
        tab.editor = {'note_id': note['id'] if note else None, 'version': note['version'] if note else None,
                      'title': note['title'] if note else '', 'body': note['body'] if note else '',
                      'tags': ', '.join(note['tags']) if note else '', 'preview': canon(note['html']) if note else '',
                      'banner': False, 'banner_text': None, 'banner_buttons': [], 'error': None, 'suggestions': [],
                      'active': -1, 'latest': None}

    def open_note(self, tab, note):
        status, _, body = self.call('GET', '/api/notes/%d' % note['id'])
        if status != 200:
            self.refresh(tab)
        else:
            self.show_editor(tab, body)

    def save(self, tab):
        editor = tab.editor
        if editor is None:
            return
        editor['error'] = None
        payload = {'title': editor['title'], 'body': editor['body'],
                   'tags': [t.strip() for t in editor['tags'].split(',') if t.strip() != '']}
        if editor['note_id'] is None:
            status, _, body = self.call('POST', '/api/notes', payload)
        else:
            status, _, body = self.call('PUT', '/api/notes/%d' % editor['note_id'], {**payload, 'version': editor['version']})
        if status == 409:
            editor['latest'] = body['error']['current']
            editor['banner'], editor['banner_text'] = True, 'This note was changed elsewhere.'
            editor['banner_buttons'] = ['Reload latest', 'Overwrite']
        elif status == 404:
            self.close(tab)
            self.refresh(tab)
        elif status == 422:
            editor['error'] = 'Invalid fields: ' + ', '.join(f['field'] for f in body['error']['fields'])
        else:
            self.close(tab)
            self.refresh(tab)

    def suggest(self, tab):
        editor = tab.editor
        parts = editor['tags'].split(',')
        fragment = parts[-1].strip().lower()
        editor['active'] = -1
        if fragment == '':
            editor['suggestions'] = []
            return
        present = [p.strip().lower() for p in parts[:-1]]
        _, _, body = self.call('GET', '/api/tags?prefix=' + __import__('urllib.parse').parse.quote(fragment, safe=''))
        editor['suggestions'] = [i['tag'] for i in body['items'] if i['tag'] not in present]

    def pick(self, tab, tag):
        editor = tab.editor
        head = editor['tags'][:editor['tags'].rfind(',') + 1] if ',' in editor['tags'] else ''
        editor['tags'] = head + (' ' if head else '') + tag + ', '
        editor['suggestions'], editor['active'] = [], -1
        tab.focus = 'Tags'

    def delete(self, tab, note):
        status, _, _ = self.call('DELETE', '/api/notes/%d' % note['id'])
        if tab.editor and tab.editor['note_id'] == note['id']:
            self.close(tab)
        self.refresh(tab)
        if status == 200:
            tab.toast = {'shown': self.ms, 'note': note['id']}

    # ---- actions
    def apply(self, step):
        do = step['do']
        if do == 'open':
            tab = Tab()
            self.tabs.append(tab)
            self.refresh(tab)
            return self.snapshot(tab)
        if do == 'restart':
            return {'restart': 'ok'}
        if do == 'api':
            status, headers, body = self.call(step['method'], step['path'], step.get('json'))
            return {'status': status, 'headers': self.headers(headers, body), 'body': body}
        tab = self.tabs[step['tab']]
        if do == 'advance':
            self.ms += step['ms']
            self.model.now = epoch(step['server_now'])
            for t in self.tabs:
                if t.toast and self.ms - t.toast['shown'] >= 10000:
                    t.toast = None
        elif do == 'reload':
            index = self.tabs.index(tab)
            self.tabs[index] = tab = Tab()
            self.refresh(tab)
        elif do == 'new_button':
            tab.focus = None
            self.show_editor(tab, None)
        elif do == 'fill':
            self.fill(tab, step['label'], step['text'])
        elif do == 'button':
            self.button(tab, step)
        elif do == 'press':
            self.press(tab, step['key'])
        elif do == 'blur':
            tab.focus = None
        elif do == 'option':
            tab.focus = None
            self.pick(tab, step['name'])
        elif do == 'archived':
            tab.focus = 'checkbox'
            if tab.archived != step['value']:
                tab.archived = step['value']
                self.refresh(tab)
        elif do == 'select':
            tab.focus = None
            tab.selected = step['item']
        if do in ('observe',) or step.get('observe'):
            return self.snapshot(tab)
        return {'done': do}

    @staticmethod
    def headers(headers, body):
        out = {k.lower(): v for k, v in headers.items()}
        if body is not None:
            out['content-type'] = 'application/json; charset=utf-8'
        return out

    def fill(self, tab, label, text):
        tab.focus = label
        if label == 'Search notes':
            tab.query = text
            self.refresh(tab)
            return
        editor = tab.editor
        key = {'Title': 'title', 'Body': 'body', 'Tags': 'tags'}[label]
        editor[key] = text
        if label == 'Body':
            editor['preview'] = canon(mdmodel.render(text))
        elif label == 'Tags':
            self.suggest(tab)

    def button(self, tab, step):
        tab.focus = None
        name = step['name']
        if 'item' in step:
            note = next(n for n in tab.items if n['id'] == step['item'])
            if name in ('Pin', 'Unpin'):
                self.button_change(tab, note, {'pinned': not note['pinned']})
            elif name in ('Archive', 'Unarchive'):
                self.button_change(tab, note, {'archived': not note['archived']})
            elif name == 'Edit':
                self.open_note(tab, note)
            elif name == 'Delete':
                self.delete(tab, note)
            return
        editor = tab.editor
        if name == 'Save':
            self.save(tab)
        elif name == 'Cancel':
            self.close(tab)
        elif name == 'Undo':
            note_id = None
            # the toast belongs to the most recent delete of this tab
            status, _, _ = self.call('POST', '/api/notes/%d/restore' % tab.toast['note'])
            tab.toast = None
            self.refresh(tab)
        elif name == 'Reload latest':
            latest = editor['latest']
            editor.update(title=latest['title'], body=latest['body'], tags=', '.join(latest['tags']),
                          version=latest['version'], preview=canon(latest['html']), banner=False, banner_text=None,
                          banner_buttons=[])
        elif name == 'Overwrite':
            editor['version'] = editor['latest']['version']
            editor.update(banner=False, banner_text=None, banner_buttons=[])
            self.save(tab)

    def press(self, tab, key):
        editor = tab.editor
        if editor is not None:
            if key == 'Control+Enter':
                self.save(tab)
                return
            if key == 'Escape':
                if editor['suggestions']:
                    editor['suggestions'], editor['active'] = [], -1
                else:
                    self.close(tab)
                return
            if tab.focus == 'Tags' and editor['suggestions']:
                if key in ('ArrowDown', 'ArrowUp'):
                    n = len(editor['suggestions'])
                    editor['active'] = min(editor['active'] + 1, n - 1) if key == 'ArrowDown' else max(editor['active'] - 1, 0)
                elif key == 'Enter' and editor['active'] >= 0:
                    self.pick(tab, editor['suggestions'][editor['active']])
            return
        if tab.focus is not None:
            return
        index = next((i for i, n in enumerate(tab.items) if n['id'] == tab.selected), -1)
        current = tab.items[index] if index >= 0 else None
        if key == 'n':
            self.show_editor(tab, None)
        elif key == '/':
            tab.focus = 'Search notes'
        elif key in ('j', 'k') and tab.items:
            nxt = (0 if index < 0 else min(index + 1, len(tab.items) - 1)) if key == 'j' else (0 if index < 0 else max(index - 1, 0))
            tab.selected = tab.items[nxt]['id']
        elif key == 'e' and current:
            self.open_note(tab, current)
        elif key == 'p' and current:
            self.button_change(tab, current, {'pinned': not current['pinned']})
        elif key == 'd' and current:
            self.delete(tab, current)

    def snapshot(self, tab):
        editor = None
        if tab.editor:
            e = tab.editor
            editor = {k: e[k] for k in ('note_id', 'version', 'title', 'body', 'tags', 'preview', 'banner', 'banner_text',
                                        'banner_buttons', 'error', 'suggestions', 'active')}
        n = len(tab.items)
        return {'items': [{'id': i['id'], 'title': i['title'] or 'Untitled', 'tags': i['tags'], 'pinned': i['pinned'],
                           'selected': i['id'] == tab.selected,
                           'buttons': ['Unpin' if i['pinned'] else 'Pin', 'Unarchive' if i['archived'] else 'Archive',
                                       'Edit', 'Delete']} for i in tab.items],
                'editor': editor, 'count': '%d note%s' % (n, '' if n == 1 else 's'), 'empty': n == 0,
                'toast': {'message': 'Note deleted', 'buttons': ['Undo'], 'role': 'status'} if tab.toast else None,
                'search': tab.query, 'archived': tab.archived, 'search_focused': tab.focus == 'Search notes'}
