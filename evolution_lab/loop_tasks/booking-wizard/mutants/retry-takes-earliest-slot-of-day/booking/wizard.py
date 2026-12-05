"""Playwright automation of the booking wizard."""
import re
import time

from playwright.sync_api import Error as PlaywrightError, sync_playwright

from .normalize import normalize_email, normalize_name, normalize_notes, normalize_phone

MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']
LABEL = re.compile(r'^\w+, (\d+) (\w+) (\d{4})$')


class Expired(Exception):
    pass


class Bookings:
    def __init__(self, page, base_url, username, password):
        self.page, self.base_url, self.username, self.password = page, base_url, username, password
        self.retrying = False

    # --- helpers
    def wait(self, check, timeout=40):
        end = time.time() + timeout
        while time.time() < end:
            if '/login' in self.page.url:
                raise Expired()
            try:
                value = check()
            except PlaywrightError:
                value = None
            if value:
                return value
            time.sleep(0.05)
        raise TimeoutError('timed out waiting')

    def login(self):
        page = self.page
        for _ in range(5):
            page.goto(self.base_url + '/login')
            page.get_by_label('Username').fill(self.username)
            page.get_by_label('Password').fill(self.password)
            page.get_by_role('button', name='Log in').click()
            page.wait_for_load_state()
            if '/login' not in page.url:
                return
        raise RuntimeError('login failed')

    def idle(self, locator):
        return locator.get_attribute('aria-busy') is None

    def choose(self, name, text):
        control = self.page.get_by_role('combobox', name=name)
        self.wait(lambda: control.is_enabled() and self.idle(control))
        if control.evaluate('e => e.tagName') == 'SELECT':
            control.select_option(label=text)
        else:
            control.click()
            self.page.get_by_role('listbox', name=name).get_by_role('option', name=text, exact=True).click()

    def click_next(self):
        self.page.get_by_role('button', name='Next', exact=True).click()

    def step(self):
        return self.page.locator('[data-testid="wizard-step"][aria-current="step"]').text_content()

    # --- calendar and slots
    def month_of(self):
        title = self.page.get_by_test_id('calendar-title').text_content().split()
        return int(title[1]), MONTHS.index(title[0]) + 1

    def goto_month(self, year, month):
        page = self.page
        grid = page.get_by_role('grid', name='Calendar')
        self.wait(lambda: self.idle(grid))
        while self.month_of() != (year, month):
            current = self.month_of()
            target = page.get_by_role('button', name='Next month' if current < (year, month) else 'Previous month')
            if target.is_disabled():
                return False
            target.click()
            self.wait(lambda: self.month_of() != current)
            self.wait(lambda: self.idle(grid))
        return True

    def enabled_days(self):
        grid = self.page.get_by_role('grid', name='Calendar')
        self.wait(lambda: self.idle(grid))
        days = []
        for cell in grid.get_by_role('gridcell').all():
            label = cell.get_attribute('aria-label')
            if label and cell.get_attribute('aria-disabled') == 'false':
                day, month, year = LABEL.match(label).groups()
                days.append('%s-%02d-%02d' % (year, MONTHS.index(month) + 1, int(day)))
        return sorted(days)

    @staticmethod
    def to_24h(label):
        match = re.match(r'^(\d+):(\d\d)(?: (AM|PM))?$', label.strip())
        hour, minute, suffix = int(match.group(1)), match.group(2), match.group(3)
        if suffix:
            hour = hour % 12 + (12 if suffix == 'PM' else 0)
        return '%02d:%s' % (hour, minute)

    def free_slots(self):
        group = self.page.get_by_role('radiogroup', name='Time slots')
        self.wait(lambda: group.is_visible() and self.idle(group))
        return [(self.to_24h(radio.text_content()), radio) for radio in group.get_by_role('radio').all() if radio.is_enabled()]

    def pick_slot(self, date, time_):
        """On the Date step: select the earliest free slot (date, time) not before the request. False if none."""
        page = self.page
        year, month = int(date[:4]), int(date[5:7])
        if not self.goto_month(year, month):
            return False
        while True:
            for day in self.enabled_days():
                if day < date:
                    continue
                label = page.get_by_role('gridcell', name=re.compile(r'^\w+, %d %s %d$' % (int(day[8:]), MONTHS[int(day[5:7]) - 1], int(day[:4]))))
                label.click()
                self.click_next()
                self.wait(lambda: self.step() == 'Time')
                for slot_time, radio in self.free_slots():
                    if day > date or slot_time >= time_ or self.retrying:
                        radio.click()
                        return True
                page.get_by_role('button', name='Back').click()
                self.wait(lambda: self.step() == 'Date')
                self.wait(lambda: self.idle(page.get_by_role('grid', name='Calendar')))
            nxt = page.get_by_role('button', name='Next month')
            if nxt.is_disabled():
                return False
            current = self.month_of()
            nxt.click()
            self.wait(lambda: self.month_of() != current)
            self.wait(lambda: self.idle(page.get_by_role('grid', name='Calendar')))

    # --- one booking
    def attempt(self, request):
        page = self.page
        self.retrying = False
        page.goto(self.base_url + '/book')
        self.wait(lambda: page.get_by_role('combobox', name='Category').is_visible())
        self.choose('Category', request['category'])
        self.choose('Service', request['service'])
        self.choose('Option', request['option'])
        self.click_next()
        self.wait(lambda: self.step() == 'Date')
        name, email = normalize_name(request['name']), normalize_email(request['email'])
        code = page.get_by_test_id('phone-hint')
        while True:
            if self.step() == 'Date':
                if not self.pick_slot(request['date'], request['time']):
                    return {'status': 'unavailable', 'code': None, 'date': None, 'time': None}
            chosen_date = None
            self.click_next()
            self.wait(lambda: self.step() == 'Details')
            hint = page.get_by_test_id('phone-hint').text_content()
            country = re.search(r'Country code (\+\d+)', hint).group(1)
            page.get_by_label('Full name').fill(name)
            page.get_by_label('Email').fill(email)
            page.get_by_label('Phone').fill(normalize_phone(request['phone'], country))
            page.get_by_label('Notes').fill(normalize_notes(request['notes']))
            attachment = request.get('attachment')
            if attachment:
                page.get_by_label('Attachment').set_input_files({'name': attachment['filename'], 'mimeType': 'text/plain',
                                                                  'buffer': attachment['content'].encode('utf-8')})
                self.wait(lambda: (page.get_by_test_id('upload-status').text_content() or '').startswith('Uploaded'))
            self.click_next()
            self.wait(lambda: self.step() == 'Review')
            summary = page.get_by_test_id('review-summary').text_content()
            date_shown = re.search(r'Date(\d{4}-\d\d-\d\d)', summary).group(1)
            time_shown = self.to_24h(re.search(r'Time(\d+:\d\d(?: [AP]M)?)Name', summary).group(1))
            page.get_by_role('button', name='Confirm booking').click()
            self.wait(lambda: page.get_by_test_id('booking-code').count() or page.get_by_test_id('booking-error').count())
            if page.get_by_test_id('booking-error').count():
                message = page.get_by_test_id('booking-error').text_content()
                if 'already have a booking' in message:
                    return {'status': 'rejected', 'code': None, 'date': None, 'time': None}
                # slot lost: the wizard is back on the Time step; return to the Date step and search again
                self.wait(lambda: self.step() == 'Time')
                self.free_slots()
                page.get_by_role('button', name='Back').click()
                self.wait(lambda: self.step() == 'Date')
                self.retrying = True
                continue
            badge = page.get_by_test_id('booking-code')
            self.wait(lambda: self.idle(badge))
            return {'status': 'booked', 'code': badge.text_content().strip(), 'date': date_shown, 'time': time_shown}


def make_bookings(base_url, username, password, bookings):
    results = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1100, 'height': 1000})
        page.set_default_timeout(20000)
        runner = Bookings(page, base_url, username, password)
        runner.login()
        for request in bookings:
            for _ in range(8):
                try:
                    results[request['ref']] = runner.attempt(request)
                    break
                except (Expired, PlaywrightError):
                    if '/login' not in page.url:
                        raise
                    runner.login()
            else:
                raise RuntimeError('too many session expiries')
        browser.close()
    return results
