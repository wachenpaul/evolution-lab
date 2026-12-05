"""Scenario builder: records requests and the responses expected by the trusted model."""
import json
import random
import urllib.parse

import shortener_model as model

START = '2031-05-17T09:30:00Z'
WORDS = ['alpha', 'bravo', 'charlie', 'delta', 'echo', 'foxtrot', 'golf', 'hotel', 'india', 'juliet', 'kilo', 'lima',
         'mike', 'november', 'oscar', 'papa', 'quebec', 'romeo', 'sierra', 'tango', 'uniform', 'victor']
NO_BODY = object()
UA_DESKTOP = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36'
UA_MOBILE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Safari/604.1'


def gen(name):
    return 'GEN_%s_' % name


class Scenario:
    """One test case. `admin` is the admin token, other tokens are plain strings."""

    def __init__(self, rng, name, limit=1000, window=60, tz=None, host='sho.rt'):
        self.rng, self.name = rng, name
        self.admin = 'adm_' + ''.join(rng.choice('abcdefghijklmnop0123456789') for _ in range(12))
        self.config = {'admin_token': self.admin, 'limit': limit, 'window': window, 'host': host,
                       'tz': tz or rng.choice(['XXX-5:30', 'XXX+8', 'XXX-13', 'XXX+11:30', 'UTC'])}
        self.model = model.Model(self.admin, limit, window)
        self.steps, self.expected = [], []
        self.t = model.iso_to_epoch(START) + rng.randint(0, 40000)
        self.ui = {'token': None, 'sort': 'created_at', 'order': 'desc', 'explicit': False, 'loaded': False}

    # ------------------------------------------------------------------ time
    def iso(self):
        return model.epoch_to_iso(self.t)

    def tick(self, low=1, high=30):
        self.t += self.rng.randint(low, high)

    def advance(self, seconds):
        self.t += seconds

    # ------------------------------------------------------------------ http
    def req(self, method, path, token=None, json_body=NO_BODY, raw=None, headers=None, save=None, dt=None, at=None,
            ua=None, ref=None, host=None, auth_raw=None, repeat_ok=False):
        if at is not None:
            self.t = at
        elif dt is None:
            self.tick()
        else:
            self.t += dt
        hdr = {}
        if token is not None:
            hdr['Authorization'] = 'Bearer ' + token
        if auth_raw is not None:
            hdr['Authorization'] = auth_raw
        if ua is not None:
            hdr['User-Agent'] = ua
        if ref is not None:
            hdr['Referer'] = ref
        if host is not None:
            hdr['Host'] = host
        hdr.update(headers or {})
        step = {'method': method, 'path': path, 'now': self.iso(), 'headers': hdr}
        body = b''
        if json_body is not NO_BODY:
            step['json'] = json_body
            body = json.dumps(json_body).encode()
        elif raw is not None:
            step['raw'] = raw
            body = raw.encode('utf-8')
        try:
            parsed_body = json.loads(body.decode('utf-8')) if body else None
        except ValueError:
            parsed_body = None
        generated = (method == 'POST' and path == '/api/links' and isinstance(parsed_body, dict)
                     and not isinstance(parsed_body.get('alias'), str))
        if generated and not save:
            self.auto = getattr(self, 'auto', 0) + 1
            save = 'auto%d' % self.auto
        if not generated:
            save = None
        if save:
            step['save'] = save
        low = {k.lower(): v for k, v in hdr.items()}
        low.setdefault('host', self.config['host'])
        parsed = urllib.parse.urlsplit(path)
        query = {}
        for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
            query.setdefault(key, value)
        # the model sees the placeholder text of generated codes
        result = self.model.handle(method, parsed.path, query, low, body, self.t, new_code=gen(save) if save else None)
        expected = {'status': result['status'], 'headers': result['headers'], 'body': result['body']}
        if save and result['status'] == 201:
            expected['gen_ok'] = True
        self.steps.append(step)
        self.expected.append(expected)
        return expected

    def post(self, token, body, **kw):
        return self.req('POST', '/api/links', token, json_body=body, **kw)

    def get(self, token, path, **kw):
        return self.req('GET', path, token, **kw)

    def hit(self, code, ua=None, ref=None, dt=None, method='GET', **kw):
        return self.req(method, '/' + code, None, ua=ua, ref=ref, dt=dt, **kw)

    def restart(self, mode='kill'):
        self.steps.append({'restart': mode})
        self.expected.append({'restart': 'ok'})

    def burst(self, kind, count, token, body=None, code=None):
        """Concurrent requests: observation is a summary computed by the driver."""
        self.tick()
        step = {'burst': kind, 'count': count, 'now': self.iso(), 'token': token, 'json': body, 'code': code}
        self.steps.append(step)
        if kind == 'alias':
            for _ in range(count):
                self.model.handle('POST', '/api/links', {}, {'authorization': 'Bearer ' + token, 'host': self.config['host']},
                                  json.dumps(body).encode(), self.t)
            self.expected.append({'burst': {'201': 1, '409': count - 1}})
        elif kind == 'codes':
            for index in range(count):
                self.model.handle('POST', '/api/links', {}, {'authorization': 'Bearer ' + token, 'host': self.config['host']},
                                  json.dumps(body).encode(), self.t, new_code='GEN_burst%d_' % index)
            self.expected.append({'burst': {'201': count, 'unique': True, 'format': True}})
        else:  # clicks: concurrent redirects
            for _ in range(count):
                self.model.handle('GET', '/' + code, {}, {'host': self.config['host']}, b'', self.t)
            self.expected.append({'burst': {'302': count}})

    # ------------------------------------------------------------------ admin page
    def _admin_fetch(self):
        token = self.ui['token']
        headers = {'host': self.config['host'], 'authorization': 'Bearer ' + (token or '')}
        return self.model.handle('GET', '/api/admin/links', {'sort': self.ui['sort'], 'order': self.ui['order']},
                                 headers, b'', self.t)

    def _snapshot(self):
        titles = {'code': 'Code', 'url': 'URL', 'status': 'Status', 'clicks': 'Clicks', 'created_at': 'Created'}
        if not self.ui['loaded']:
            return {'error': None, 'total': None, 'table': False, 'sort': None, 'rows': []}
        result = self._admin_fetch()
        self.ui['ok'] = result['status'] == 200
        if result['status'] != 200:
            return {'error': 'Access denied' if result['status'] in (401, 403) else 'Request failed', 'total': None,
                    'table': False, 'sort': None, 'rows': []}
        body = result['body']
        self.ui['rendered'] = {i['code']: i['disabled'] for i in body['items']}
        sort = {t: 'none' for t in titles.values()}
        if self.ui['explicit']:
            sort[titles[self.ui['sort']]] = 'ascending' if self.ui['order'] == 'asc' else 'descending'
        return {'error': None, 'total': '%d link%s' % (body['total'], '' if body['total'] == 1 else 's'), 'table': True,
                'sort': sort,
                'rows': [[i['code'], i['url'], i['status'], str(i['clicks']), i['created_at'],
                          ['Enable' if i['disabled'] else 'Disable', 'Delete']] for i in body['items']]}

    def ui_step(self, action, dt=None, **args):
        """Performs a page action; `action` is open, load, enter, sort, toggle, delete, reload."""
        if dt is None:
            self.tick()
        else:
            self.t += dt
        step = {'ui': action, 'now': self.iso(), **args}
        ui = self.ui
        dialog = None
        if action in ('open', 'reload'):
            ui.update({'token': None, 'sort': 'created_at', 'order': 'desc', 'explicit': False, 'loaded': False})
        elif action in ('load', 'enter'):
            ui['token'] = args['token']
            ui['loaded'] = True
        elif action == 'sort' and not ui.get('ok'):
            pass  # the table is hidden: nothing can be clicked
        elif action == 'sort':
            names = {'Code': 'code', 'URL': 'url', 'Status': 'status', 'Clicks': 'clicks', 'Created': 'created_at'}
            column = names[args['column']]
            if ui['explicit'] and ui['sort'] == column:
                ui['order'] = 'desc' if ui['order'] == 'asc' else 'asc'
            else:
                ui['sort'], ui['order'] = column, 'asc'
            ui['explicit'] = True
        elif action in ('toggle', 'delete'):
            rendered = ui.get('rendered', {})
            assert ui.get('ok') and args['code'] in rendered, 'button must exist'
            link = self.model.find(args['code'])
            headers = {'host': self.config['host'], 'authorization': 'Bearer ' + ui['token']}
            if action == 'toggle':
                if link is not None:
                    self.model.handle('PATCH', '/api/links/' + link['code'], {}, headers,
                                      json.dumps({'disabled': not rendered[args['code']]}).encode(), self.t)
            else:
                dialog = 'Delete %s?' % args['code']
                if args.get('accept', True) and link is not None:
                    self.model.handle('DELETE', '/api/links/' + link['code'], {}, headers, b'', self.t)
        self.steps.append(step)
        snap = self._snapshot()
        snap['dialog'] = dialog
        self.expected.append({'ui': snap})

    def case(self):
        return {'name': self.name, 'config': self.config, 'steps': self.steps}, {'steps': self.expected}
