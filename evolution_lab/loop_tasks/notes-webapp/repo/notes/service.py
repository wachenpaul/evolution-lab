"""Notes logic. Everything lives in memory for now (TODO: persist in --data-dir with sqlite3)."""
import json
import time

from .markdown import render


class ApiError(Exception):
    def __init__(self, status, code, **extra):
        super().__init__(code)
        self.status, self.code, self.extra = status, code, extra

    def payload(self):
        return {'error': {'code': self.code, 'message': self.code, **self.extra}}


def now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


class Store:
    def __init__(self, data_dir, now):
        self.notes, self.next_id = {}, 1

    def view(self, note):
        return {**note, 'html': render(note['body'])}

    def body(self, raw):
        try:
            return json.loads(raw.decode('utf-8'))
        except ValueError:
            raise ApiError(400, 'invalid_json')

    def list_notes(self, query):
        items = [self.view(n) for n in self.notes.values()]
        q = query.get('q', '').lower()
        if q:
            items = [n for n in items if q in n['title'].lower() or q in n['body'].lower()]
        return 200, {}, {'items': sorted(items, key=lambda n: -n['id'])}

    def create(self, raw):
        data = self.body(raw)
        note = {'id': self.next_id, 'title': data.get('title', ''), 'body': data.get('body', ''),
                'tags': data.get('tags', []), 'pinned': False, 'archived': False, 'version': 1,
                'created_at': now_iso(), 'updated_at': now_iso()}
        self.notes[note['id']] = note
        self.next_id += 1
        return 201, {}, self.view(note)

    def get(self, note_id):
        if note_id not in self.notes:
            raise ApiError(404, 'not_found')
        return 200, {}, self.view(self.notes[note_id])

    def replace(self, note_id, raw):
        if note_id not in self.notes:
            raise ApiError(404, 'not_found')
        note = self.notes[note_id]
        note.update({k: v for k, v in self.body(raw).items() if k in ('title', 'body', 'tags')})
        note['version'] += 1
        return 200, {}, self.view(note)

    def render(self, raw):
        return 200, {}, {'html': render(self.body(raw).get('markdown', ''))}
