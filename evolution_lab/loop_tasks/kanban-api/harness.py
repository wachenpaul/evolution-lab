"""Scenario builder: records requests and the expected responses computed by the trusted model."""
import importlib.util
import json
import os
import random
import re
import sys

import kanban_model as model

NOJSON = object()
START = '2030-03-14T08:00:00Z'
CONTENT_TYPE = 'application/json; charset=utf-8'
WORDS = ['alpha', 'bravo', 'charlie', 'delta', 'echo', 'foxtrot', 'golf', 'hotel', 'india', 'juliet', 'kilo', 'lima',
         'mike', 'november', 'oscar', 'papa', 'quebec', 'romeo', 'sierra', 'tango', 'uniform', 'victor', 'whiskey']
UNICODE_WORDS = ['Straße', 'ÉCOLE', 'naïve', '日本語', '\U0001f600 smile', 'café', 'İstanbul',
                 'Σίσυφος']


class Resp:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body


class Scenario:
    def __init__(self, rng, name):
        self.rng, self.name = rng, name
        self.model = model.Model()
        self.steps, self.expected = [], []
        self.t = model.iso_to_epoch(START) + rng.randint(0, 5000)
        self.tokens = {}
        self.users = {}

    def iso(self):
        return model.epoch_to_iso(self.t)

    def tick(self, low=1, high=20):
        self.t += self.rng.randint(low, high)

    def req(self, method, path, json=NOJSON, raw=None, auth=None, auth_raw=None, headers=None, save=None, dt=None,
            expect=None, at=None):
        if at is not None:
            self.t = at
        elif dt is None:
            self.tick()
        else:
            self.t += dt
        step = {'method': method, 'path': path, 'now': self.iso()}
        model_headers = {}
        body_text = None
        if json is not NOJSON:
            step['json'] = json
            body_text = __import__('json').dumps(json)
        elif raw is not None:
            step['raw'] = raw
            body_text = raw
        if auth is not None:
            step['auth'] = auth
            model_headers['authorization'] = 'Bearer ' + self.tokens.get(auth, 'no-token-saved')
        if auth_raw is not None:
            step['auth_raw'] = auth_raw
            model_headers['authorization'] = re.sub(
                r'\{(tok|TOK|tok-1):(\w+)\}',
                lambda m: self.tokens.get(m.group(2), 'none') if m.group(1) == 'tok' else 'no-such-token', auth_raw)
        for key, value in (headers or {}).items():
            step.setdefault('headers', {})[key] = value
            model_headers[key.lower()] = value
        if save:
            step['save'] = save
        status, response_headers, body = self.model.handle(method, path, model_headers, body_text, self.t)
        if status == 200 and isinstance(body, dict) and 'token' in body:
            if save:
                self.tokens[save] = body['token']
            body = dict(body, token='<token>')
        expected_headers = dict(response_headers)
        if body is not None and status not in (204, 304):
            expected_headers['Content-Type'] = CONTENT_TYPE
        self.steps.append(step)
        self.expected.append({'status': status, 'headers': {k.lower(): v for k, v in expected_headers.items()},
                              'body': body})
        if expect is not None:
            assert status == expect, (self.name, method, path, status, expect, body)
        return Resp(status, response_headers, body)

    def restart(self, mode='term'):
        self.steps.append({'restart': mode})
        self.expected.append({'restart': 'ok'})

    def scan(self, secrets):
        self.steps.append({'scan': list(secrets)})
        self.expected.append({'scan': {'found': []}})

    # ---------------------------------------------------------------- helpers
    def user(self, name, password=None):
        password = password or ('pw-' + name + '-' + str(self.rng.randint(1000, 9999)))
        self.users[name] = password
        self.req('POST', '/register', {'username': name, 'password': password}, expect=201)
        return self.login(name)

    def login(self, name):
        return self.req('POST', '/login', {'username': name, 'password': self.users[name]}, save=name, expect=200)

    def me(self, name):
        return self.req('GET', '/me', auth=name, expect=200).body['id']

    def board(self, owner, name=None):
        return self.req('POST', '/boards', {'name': name or self.word()}, auth=owner, expect=201).body['id']

    def member(self, owner, board, username, role):
        return self.req('POST', '/boards/%d/members' % board, {'username': username, 'role': role}, auth=owner,
                        expect=201)

    def column(self, owner, board, name=None, wip=None, position=None):
        body = {'name': name or self.word()}
        if wip is not None:
            body['wip_limit'] = wip
        if position is not None:
            body['position'] = position
        return self.req('POST', '/boards/%d/columns' % board, body, auth=owner, expect=201).body['id']

    def card(self, user, board, column, title=None, expect=201, **fields):
        body = {'title': self.word() if title is None else title, **fields}
        return self.req('POST', '/boards/%d/columns/%d/cards' % (board, column), body, auth=user, expect=expect)

    def version(self, card_id):
        return self.model.cards[card_id]['version']

    def match(self, card_id):
        return {'If-Match': '"%d"' % self.version(card_id)}

    def word(self):
        return self.rng.choice(WORDS) + '-' + str(self.rng.randint(1, 999))

    def case(self):
        return {'name': self.name, 'steps': self.steps}, {'steps': self.expected}


