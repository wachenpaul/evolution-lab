"""Scenario builders for notes-webapp (API scenarios and browser scenarios)."""
import json
import random

import nmodel

START = '2030-05-06T07:08:09Z'
NOJSON = object()
WORDS = ['alpha', 'bravo', 'charlie', 'delta', 'echo', 'foxtrot', 'golf', 'hotel', 'india', 'juliet', 'kilo', 'lima',
         'mike', 'november', 'oscar', 'papa', 'quebec', 'romeo', 'sierra', 'tango']
TAGS = ['work', 'home', 'idea', 'todo', 'urgent', 'later', 'ref', 'x1', 'a-b', 'travel', 'books', 'code']
UNI = ['Straße', 'ÉCOLE', 'naïve', '日本語', '\U0001f600 smile', 'café', 'İstanbul']


class Api:
    def __init__(self, rng, name):
        self.rng, self.name = rng, name
        self.model = nmodel.NotesModel(START)
        self.steps, self.expected = [], []

    def req(self, method, path, body=NOJSON, raw=None, expect=None):
        step = {'method': method, 'path': path}
        text = None
        if body is not NOJSON:
            step['json'] = body
            text = json.dumps(body)
        elif raw is not None:
            step['raw'] = raw
            text = raw
        status, headers, out = self.model.handle(method, path, text)
        self.steps.append(step)
        self.expected.append({'status': status, 'headers': Sim_headers(headers, out), 'body': out})
        if expect is not None:
            assert status == expect, (self.name, method, path, status, expect, out)
        return type('R', (), {'status': status, 'body': out})

    def clock(self, now=None, delta=None):
        if now is None:
            now = nmodel.iso(self.model.now + delta)
        return self.req('POST', '/api/test/clock', {'now': now}, expect=200)

    def restart(self, mode='term'):
        self.steps.append({'restart': mode})
        self.expected.append({'restart': 'ok'})

    def note(self, title=None, body=None, tags=None, **extra):
        payload = dict(extra)
        if title is not None:
            payload['title'] = title
        if body is not None:
            payload['body'] = body
        if tags is not None:
            payload['tags'] = tags
        return self.req('POST', '/api/notes', payload, expect=201).body

    def case(self):
        return ({'name': self.name, 'kind': 'api', 'start': START, 'steps': self.steps},
                {'steps': self.expected})


def Sim_headers(headers, body):
    out = {k.lower(): v for k, v in headers.items()}
    if body is not None:
        out['content-type'] = 'application/json; charset=utf-8'
    return out


class Ui:
    def __init__(self, rng, name):
        self.rng, self.name = rng, name
        self.model = nmodel.NotesModel(START)
        self.sim = nmodel.Sim(self.model)
        self.steps, self.expected = [], []
        self.now = self.model.now

    def do(self, do, tab=0, **kw):
        step = {'do': do, 'tab': tab, **kw}
        if do == 'advance':
            self.now += kw['seconds']
            step.update(ms=kw['seconds'] * 1000, server_now=nmodel.iso(self.now))
            step.pop('seconds')
        self.steps.append(step)
        self.expected.append(self.sim.apply(step))
        return self.expected[-1]

    def open(self):
        self.do('open', tab=len(self.sim.tabs))
        return len(self.sim.tabs) - 1

    def api(self, method, path, body=None):
        self.do('api', method=method, path=path, **({'json': body} if body is not None else {}))
        return self.expected[-1]['body']

    def restart(self, mode='term'):
        self.do('restart', mode=mode)

    def case(self):
        return ({'name': self.name, 'kind': 'ui', 'start': START, 'browser_time': START, 'steps': self.steps},
                {'steps': self.expected})
