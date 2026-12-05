"""In-memory storage. TODO: durable storage under --data-dir, clicks, rate-limit counters."""
import secrets
import time

ALPHABET = 'abcdefghijklmnopqrstuvwxyz0123456789'


class Store:
    def __init__(self):
        self.links = {}
        self.next_id = 1

    def new_code(self):
        while True:
            code = ''.join(secrets.choice(ALPHABET) for _ in range(6))
            if code not in self.links:
                return code

    def add(self, owner, code, url):
        link = {'id': self.next_id, 'code': code, 'url': url, 'owner': owner,
                'created_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
        self.next_id += 1
        self.links[code] = link
        return link

    def view(self, link, host):
        return {'code': link['code'], 'short_url': 'http://%s/%s' % (host, link['code']), 'url': link['url'],
                'created_at': link['created_at']}
