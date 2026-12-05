import pytest

playwright = pytest.importorskip('playwright.sync_api')
playwright_expect = playwright.expect


def test_create_a_note_in_the_browser(server):
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(server.url + '/')
        page.get_by_role('button', name='New note', exact=True).click()
        page.get_by_label('Title', exact=True).fill('From the UI')
        page.get_by_label('Body', exact=True).fill('# Heading')
        playwright_expect(page.locator('[data-testid=preview]')).to_have_text('Heading')
        assert page.locator('[data-testid=preview]').inner_html() == '<h1>Heading</h1>'
        page.get_by_role('button', name='Save', exact=True).click()
        page.get_by_text('From the UI').wait_for()
        playwright_expect(page.locator('[data-testid=note-count]')).to_have_text('1 note')
        browser.close()
