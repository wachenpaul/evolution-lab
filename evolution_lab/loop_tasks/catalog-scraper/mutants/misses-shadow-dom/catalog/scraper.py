"""Playwright scraper for the shop catalog."""
import re
import time

from playwright.sync_api import TimeoutError as PlaywrightTimeout, sync_playwright

from .money import parse_price

DEADLINE = 90


def collapse(text):
    return ' '.join((text or '').split())


def wait_until(check, timeout=60, interval=0.05):
    end = time.time() + timeout
    while time.time() < end:
        result = check()
        if result:
            return result
        time.sleep(interval)
    raise TimeoutError('condition not met')


def load_everything(page):
    box = page.get_by_label('Show out of stock')
    box.check()
    end = page.get_by_test_id('end-of-results')
    more = page.get_by_role('button', name='Load more')
    retry = page.get_by_test_id('error-banner').get_by_role('button', name='Retry')
    loading = page.get_by_test_id('loading')
    deadline = time.time() + DEADLINE
    while time.time() < deadline:
        if end.is_visible():
            return
        if retry.is_visible():
            retry.click()
        elif more.is_visible():
            more.click()
        elif not loading.is_visible():
            page.evaluate('window.scrollTo(0, document.body.scrollHeight)')
        time.sleep(0.05)
    raise TimeoutError('catalog did not finish loading')


def card_text(card, testid):
    text = card.evaluate('(e, t) => { const n = e.querySelector(`[data-testid="${t}"]`); return n ? n.textContent : null; }', testid)
    return collapse(text) if text is not None else None


def read_availability(text):
    text = collapse(text).lower()
    if text.startswith('only'):
        return 'low_stock', int(re.search(r'\d+', text).group())
    return {'in stock': 'in_stock', 'out of stock': 'out_of_stock', 'pre-order': 'preorder'}[text], None


def read_modal(page, card):
    card.get_by_role('button', name='Details').click()
    modal = page.get_by_test_id('detail-modal')
    modal.wait_for()
    area = modal.get_by_test_id('spec-area')
    variant_area = modal.get_by_test_id('variant-area')
    while True:
        wait_until(lambda: area.get_attribute('aria-busy') is None, 60)
        error = modal.get_by_test_id('spec-error')
        if error.count():
            error.get_by_role('button', name='Retry').click()
            continue
        break
    show_all = modal.get_by_role('button', name='Show all specs')
    if show_all.count():
        show_all.click()
    specs = {}
    for row in modal.get_by_test_id('spec-row').all():
        specs[collapse(row.get_by_test_id('spec-key').text_content())] = collapse(row.get_by_test_id('spec-value').text_content())
    wait_until(lambda: variant_area.get_attribute('aria-busy') is None, 60)
    variants = []
    select = modal.get_by_test_id('variant-select')
    price_box = modal.get_by_test_id('modal-price')
    if select.count():
        options = select.locator('option').all()
        for index, option in enumerate(options):
            value, label = option.get_attribute('value'), collapse(option.text_content())
            if index:
                select.select_option(value)
            wait_until(lambda: price_box.get_attribute('aria-busy') is None, 30)
            currency, cents = parse_price(price_box.text_content())
            available = not label.endswith('(sold out)')
            if not available:
                label = collapse(label[:-len('(sold out)')])
            variants.append({'label': label, 'price_cents': cents, 'available': available})
    modal.get_by_role('button', name='Close').click()
    modal.wait_for(state='detached')
    return specs, variants


def scrape_catalog(base_url):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width': 1280, 'height': 900})
        page.set_default_timeout(30000)
        page.add_locator_handler(page.get_by_test_id('cookie-banner'),
                                 lambda banner: banner.get_by_role('button', name='Accept all').click())
        page.goto(base_url)
        load_everything(page)
        products = []
        cards = page.locator('[data-testid="product-list"] [data-testid="product-card"]')
        for card in cards.all():
            sku = card.get_attribute('data-sku')
            currency, price = parse_price(card_text(card, 'price'))
            old = card_text(card, 'old-price')
            availability, left = read_availability(card_text(card, 'stock-badge') or 'In stock')
            specs, variants = read_modal(page, card)
            products.append({'sku': sku, 'name': card_text(card, 'name'), 'brand': card_text(card, 'brand'),
                             'category': card_text(card, 'category'), 'currency': currency, 'price_cents': price,
                             'list_price_cents': parse_price(old)[1] if old else None, 'availability': availability,
                             'stock_left': left, 'variants': variants, 'specs': specs})
        browser.close()
    return sorted(products, key=lambda p: p['sku'])
