"""Playwright automation of the admin dashboard. TODO."""
from playwright.sync_api import sync_playwright

from .criteria import table_level_match  # noqa: F401


def run_audit(base_url, username, password, criteria):
    """Return the audit report described in the statement."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(base_url + '/login')
        raise NotImplementedError('log in, read the dashboard date, scan the user table, open the user details')
