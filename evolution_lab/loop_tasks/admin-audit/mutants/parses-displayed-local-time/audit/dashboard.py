"""Playwright automation of the admin dashboard."""
import re
import time

from playwright.sync_api import Error as PlaywrightError, sync_playwright

from .criteria import detail_match, table_level_match

CREATED = re.compile(r'^Created API key (\S+) \(')


class Expired(Exception):
    pass


class Dashboard:
    def __init__(self, page, base_url, username, password):
        self.page, self.base, self.username, self.password = page, base_url, username, password

    # --- plumbing
    def pump(self):
        """Handle the rate limit toast (page and activity frame) and detect an expired session."""
        if '/login' in self.page.url:
            raise Expired()
        scopes = [self.page, self.page.frame_locator('iframe[title="Activity log"]')]
        for scope in scopes:
            toast = scope.get_by_test_id('rate-limit-toast')
            if toast.count() and toast.is_visible():
                time.sleep(int(toast.get_attribute('data-retry-after') or '1') + 0.1)
                toast.get_by_role('button', name='Retry').click()

    def wait(self, check, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            try:
                self.pump()
                value = check()
            except PlaywrightError:
                if '/login' in self.page.url:
                    raise Expired()
                value = None
            if value:
                return value
            time.sleep(0.05)
        raise TimeoutError('timed out')

    def login(self):
        page = self.page
        for _ in range(5):
            page.goto(self.base + '/login')
            page.get_by_label('Username').fill(self.username)
            page.get_by_label('Password').fill(self.password)
            page.get_by_role('button', name='Sign in').click()
            page.wait_for_load_state()
            if '/login' not in page.url:
                return
        raise RuntimeError('login failed')

    def unit(self, work):
        """Run a unit of work; after a session timeout sign in again and repeat it from the start."""
        for _ in range(12):
            try:
                return work()
            except (Expired, PlaywrightError):
                if '/login' not in self.page.url:
                    raise
                self.login()
        raise RuntimeError('session keeps expiring')

    # --- dashboard and table
    def summary(self):
        def work():
            self.page.goto(self.base + '/')
            date = self.page.get_by_test_id('as-of-date')
            self.wait(lambda: date.get_attribute('aria-busy') is None and date.is_visible())
            total = self.page.get_by_test_id('stat-users')
            self.wait(lambda: total.text_content().strip().isdigit())
            return date.text_content().strip(), int(total.text_content())
        return self.unit(work)

    def choose(self, label, text):
        combo = self.page.get_by_role('combobox', name=label)
        combo.click()
        self.page.get_by_role('listbox', name=label).get_by_role('option', name=text, exact=True).click()
        self.wait(lambda: self.page.get_by_role('table', name='Users').get_attribute('aria-busy') is None)

    def read_rows(self):
        rows = []
        for row in self.page.get_by_test_id('user-row').all():
            last = row.get_by_test_id('cell-last-login')
            rows.append({'id': row.get_attribute('data-user-id'), 'name': row.get_by_test_id('user-link').text_content().strip(),
                         'username': row.get_by_test_id('cell-username').text_content().strip(),
                         'email': row.get_by_test_id('cell-email').text_content().strip(),
                         'role': row.get_by_test_id('cell-role').text_content().strip(),
                         'status': row.get_by_test_id('cell-status').text_content().strip(),
                         'last_login': self.local_text(last)})
        return rows

    @staticmethod
    def local_text(cell):
        text = cell.text_content().strip()
        if text == 'Never':
            return None
        return text[:10] + 'T' + text[11:16] + ':00Z'

    def scan(self, role=None):
        def work():
            page = self.page
            page.goto(self.base + '/users')
            table = page.get_by_role('table', name='Users')
            self.wait(lambda: table.get_attribute('aria-busy') is None and page.get_by_test_id('page-info').text_content())
            if role:
                self.choose('Role', role.capitalize())
            found = {}
            while True:
                self.wait(lambda: table.get_attribute('aria-busy') is None)
                info = page.get_by_test_id('page-info').text_content()
                for row in self.read_rows():
                    found[row['id']] = row
                nxt = page.get_by_role('button', name='Next page')
                if nxt.is_disabled():
                    return found
                nxt.click()
                self.wait(lambda: page.get_by_test_id('page-info').text_content() != info)
        return self.unit(work)

    # --- one user
    def details(self, user):
        def work():
            page = self.page
            page.goto(self.base + '/users/' + user['id'])
            panel = page.get_by_role('tabpanel')
            self.wait(lambda: panel.get_attribute('aria-busy') is None)
            page.get_by_role('tab', name='Security').click()
            self.wait(lambda: panel.get_attribute('aria-busy') is None and page.get_by_test_id('mfa-status').count())
            mfa = page.get_by_test_id('mfa-status').text_content().strip() == 'Enabled'
            page.get_by_role('tab', name='API keys').click()
            self.wait(lambda: panel.get_attribute('aria-busy') is None and (page.get_by_test_id('key-row').count() or page.get_by_test_id('no-keys').count()))
            keys = []
            for row in page.get_by_test_id('key-row').all():
                keys.append({'id': row.get_by_test_id('key-id').text_content().strip(), 'name': row.get_by_test_id('key-name').text_content().strip(),
                             'status': row.get_by_test_id('key-status').text_content().strip().lower(),
                             'created_at': row.get_by_test_id('key-created').get_attribute('datetime')})
            creators = {}
            if keys:
                page.get_by_role('tab', name='Activity').click()
                frame = page.frame_locator('iframe[title="Activity log"]')
                entries = frame.get_by_test_id('log-entry')
                seen = 0
                while True:
                    self.wait(lambda: entries.count() > seen or frame.get_by_test_id('log-end').is_visible())
                    for entry in entries.all()[seen:]:
                        match = CREATED.match(entry.get_by_test_id('log-detail').text_content().strip())
                        if match and entry.get_by_test_id('log-action').text_content().strip() == 'api_key.created':
                            creators[match.group(1)] = entry.get_by_test_id('log-actor').text_content().strip()
                    seen = entries.count()
                    if all(k['id'] in creators for k in keys) or frame.get_by_test_id('log-end').is_visible():
                        break
                    frame.get_by_role('button', name='Load older events').click()
            for key in keys:
                key['created_by'] = creators[key['id']]
            return {'mfa_enabled': mfa, 'api_keys': sorted(keys, key=lambda k: k['id'])}
        return self.unit(work)


def run_audit(base_url, username, password, criteria):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1200, 'height': 900})
        page.set_default_timeout(30000)
        dash = Dashboard(page, base_url, username, password)
        dash.login()
        as_of, total = dash.summary()
        roles = criteria.get('roles')
        users = {}
        for role in (roles if roles is not None and len(roles) <= 2 else [None]):
            users.update(dash.scan(role))
        matches = []
        for user in sorted(users.values(), key=lambda u: u['id']):
            if not table_level_match(user, criteria, as_of):
                continue
            details = dash.details(user)
            if detail_match(user, details, criteria):
                matches.append({'id': user['id'], 'name': user['name'], 'username': user['username'], 'email': user['email'],
                                'role': user['role'], 'status': user['status'], 'last_login': user['last_login'], **details})
        browser.close()
    return {'as_of': as_of, 'total_users': total, 'matches': matches}
