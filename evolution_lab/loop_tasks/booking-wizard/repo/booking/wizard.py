"""Playwright automation of the booking wizard. TODO."""
from playwright.sync_api import sync_playwright

from .normalize import normalize_email, normalize_name, normalize_notes, normalize_phone  # noqa: F401


def make_bookings(base_url, username, password, bookings):
    """Return {ref: {"status": "booked"|"unavailable"|"rejected", "code": str|None, "date": str|None, "time": str|None}}."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(base_url + '/login')
        raise NotImplementedError('log in, run the wizard for every booking')
