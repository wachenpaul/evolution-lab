"""Playwright scraper for the shop catalog. TODO: everything below the helpers."""
from playwright.sync_api import sync_playwright

from .money import parse_price  # noqa: F401


def collapse(text):
    return ' '.join((text or '').split())


def scrape_catalog(base_url):
    """Return the list of normalized product dicts, sorted by sku."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(base_url)
        raise NotImplementedError('load all products, open every detail dialog, normalize')
