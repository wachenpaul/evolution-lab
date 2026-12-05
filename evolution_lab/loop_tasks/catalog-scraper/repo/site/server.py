"""Dev copy of the "Northwind Shop" catalog web app (standard library only).

    python site/server.py --port 8000 [--config site/config.json]

The page is rendered by JavaScript from JSON endpoints. The hidden evaluation runs other variants of this app
(different data, sizes, delays, pagination mode, class names and DOM nesting); see the task statement for the
contract that stays stable. The config keys below are only a testbed: the real variants may use others.
"""
import argparse
import html
import json
import random
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

NB, NNB = ' ', ' '
DEFAULTS = {
    'products': [], 'mode': 'button', 'page_size': 8, 'auto_pages': 2, 'delay_ms': [40, 400], 'fail_rate': 0.0,
    'hide_oos_default': True, 'cookie': {'times_ms': [], 'after_requests': []}, 'collapse_specs': 4,
    'api_prefix': 'api', 'nonce': 'dev-nonce', 'seed': 1, 'decoys': False,
    'skin': {'classes': {}, 'wrap': 0, 'shadow': ['brand', 'stock'], 'shadow_depth': 1, 'layout': 'grid'},
}
CLASS_NAMES = ['page', 'toolbar', 'list', 'card', 'cardbody', 'name', 'price', 'old', 'badge', 'btn', 'modal', 'backdrop',
               'banner', 'specs', 'row', 'meta', 'end', 'status', 'toast']


def group(digits, style):
    if style == 'indian' and len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        return ','.join(parts + [tail])
    return digits


def thousands(digits, sep):
    out = []
    while len(digits) > 3:
        out.insert(0, digits[-3:])
        digits = digits[:-3]
    return sep.join([digits] + out) if not out else sep.join([digits] + out)


def fmt_money(minor, currency, locale):
    """Display format per currency/locale (documented in the task statement)."""
    if currency == 'JPY':
        return '¥' + thousands(str(minor), ',')
    whole, frac = divmod(minor, 100)
    w = str(whole)
    if locale in ('en-US', 'en-CA', 'en-AU', 'en-GB', 'en-IN'):
        g = group(w, 'indian') if locale == 'en-IN' else thousands(w, ',')
        body = g if frac == 0 else f'{g}.{frac:02d}'
        sym = {'en-US': '$', 'en-CA': 'CA$', 'en-AU': 'A$', 'en-GB': '£', 'en-IN': '₹'}[locale]
        return sym + body
    if locale == 'de-DE':
        return f'{thousands(w, ".")},{frac:02d}{NB}€'
    if locale == 'fr-FR':
        return f'{thousands(w, NNB)},{frac:02d}{NB}€'
    if locale == 'nl-NL':
        return f'€{NB}{thousands(w, ".")},{frac:02d}'
    if locale == 'de-CH':
        return f'CHF{NB}{thousands(w, chr(0x2019))}.{frac:02d}'
    if locale == 'sv-SE':
        return f'{thousands(w, NB)},{frac:02d}{NB}kr'
    if locale == 'pt-BR':
        return f'R${NB}{thousands(w, ".")},{frac:02d}'
    raise ValueError(locale)


class State:
    def __init__(self, config):
        self.cfg = {**DEFAULTS, **config}
        self.cfg['skin'] = {**DEFAULTS['skin'], **config.get('skin', {})}
        self.cfg['cookie'] = {**DEFAULTS['cookie'], **config.get('cookie', {})}
        self.products = {p['sku']: p for p in self.cfg['products']}
        self.rng = random.Random(self.cfg['seed'])
        self.lock = threading.Lock()
        self.fail_streak = 0
        order = list(self.cfg['products'])
        random.Random(self.cfg['seed'] + 7).shuffle(order)
        self.relevance = order

    def delay(self):
        lo, hi = self.cfg['delay_ms']
        with self.lock:
            value = self.rng.uniform(lo, hi)
        time.sleep(value / 1000)

    def should_fail(self):
        with self.lock:
            if self.fail_streak < 2 and self.rng.random() < self.cfg['fail_rate']:
                self.fail_streak += 1
                return True
            self.fail_streak = 0
            return False

    def card(self, p):
        loc, cur = p['locale'], p['currency']
        out = {'sku': p['sku'], 'name': p['name_html'] if 'name_html' in p else html.escape(p['name']),
               'brand': html.escape(p['brand']), 'category': html.escape(p['category']),
               'price': fmt_money(p['price_cents'], cur, loc), 'old': None, 'stock': stock_text(p), 'variants': len(p['variants'])}
        if p.get('list_price_cents'):
            out['old'] = fmt_money(p['list_price_cents'], cur, loc)
        return out

    def listing(self, offset, limit, sort, include_oos):
        items = self.relevance if sort == 'relevance' else list(self.cfg['products'])
        if sort == 'name':
            items = sorted(items, key=lambda p: (p['name'].casefold(), p['sku']))
        elif sort == 'price-asc':
            items = sorted(items, key=lambda p: (p['price_cents'], p['sku']))
        elif sort == 'price-desc':
            items = sorted(items, key=lambda p: (-p['price_cents'], p['sku']))
        if not include_oos:
            items = [p for p in items if p['availability'] != 'out_of_stock']
        page = items[offset:offset + limit]
        nxt = offset + limit if offset + limit < len(items) else None
        return {'items': [self.card(p) for p in page], 'total': len(items), 'next': nxt}


def stock_text(p):
    a = p['availability']
    if a == 'low_stock':
        return f"Only {p['stock_left']} left"
    return {'in_stock': 'In stock', 'out_of_stock': 'Out of stock', 'preorder': 'Pre-order'}[a]


def render_value(text, rng):
    text = html.escape(text)
    if ' ' in text and rng.random() < 0.5:
        i = text.index(' ')
        return text[:i] + ' \n    <span class="x">' + text[i + 1:] + '</span>\n  '
    return '  ' + text + ' '


CSS = """
body{font-family:system-ui,sans-serif;margin:0;background:#fafafa;color:#222}
.{page}{max-width:1100px;margin:0 auto;padding:16px}.{toolbar}{display:flex;gap:16px;align-items:center;margin:12px 0}
.{list}{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px}
.{card}{background:#fff;border:1px solid #ddd;border-radius:6px;padding:12px;min-height:150px}
.{old}{color:#888;margin-left:8px}.{badge}{display:inline-block;font-size:12px;padding:2px 6px;background:#eef;border-radius:4px}
.{btn}{cursor:pointer;padding:6px 12px}.{backdrop}{position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:50;display:flex;align-items:center;justify-content:center}
.{modal}{background:#fff;padding:20px;border-radius:8px;min-width:420px;max-width:640px;max-height:80vh;overflow:auto}
.{banner}{position:fixed;inset:0;z-index:100;background:rgba(255,255,255,.92);display:flex;align-items:center;justify-content:center}
.{banner} div{background:#fff;border:2px solid #333;padding:24px;max-width:420px}
.{toast}{background:#fee;border:1px solid #c33;padding:8px;margin:8px 0}.{status}{color:#666}
dl{margin:8px 0}.{row}{display:flex;gap:8px;border-bottom:1px solid #eee;padding:2px 0}.{row} dt{font-weight:600;min-width:140px}.{row} dd{margin:0}
.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
"""

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Northwind Shop</title>
<style>__CSS__</style></head><body>
<div class="__page__"><header><h1>Northwind Shop</h1></header>
<div class="__toolbar__" role="group" aria-label="Catalog controls">
<label>Sort by <select id="sort" aria-label="Sort by"><option value="relevance">Relevance</option>
<option value="name">Name (A–Z)</option><option value="price-asc">Price: low to high</option>
<option value="price-desc">Price: high to low</option></select></label>
<label><input type="checkbox" id="oos"> Show out of stock</label>
<span data-testid="result-summary" role="status" id="summary"></span></div>
<div id="errors" aria-live="polite"></div>
<main>__WRAP_OPEN__<div data-testid="product-list" class="__list__" id="list"></div>__WRAP_CLOSE__
<div data-testid="scroll-sentinel" id="sentinel" aria-hidden="true" style="height:4px"></div>
<div id="more-slot" style="margin:16px 0"></div>
<p data-testid="loading" role="status" id="loading" class="__status__" hidden>Loading…</p>
<p data-testid="end-of-results" id="end" class="__end__" hidden>End of results</p>
<p data-testid="empty-state" id="empty" hidden>No products found</p></main>
__DECOY__
<div id="overlay-root"></div></div>
<script>window.APP = __APP__;</script><script>__JS__</script></body></html>"""

JS = r"""
(function(){
const A = window.APP, C = A.classes, S = A.shadow;
const $ = (id) => document.getElementById(id);
let offset = 0, total = null, loading = false, pages = 0, requests = 0, generation = 0, ended = false;
function esc(s){ const d = document.createElement('div'); d.textContent = s; return d.innerHTML; }
async function api(path, qs){
  requests++;
  const resp = await fetch('/' + A.prefix + path + (qs ? '?' + new URLSearchParams(qs) : ''), {headers: {'X-Nonce': A.nonce}});
  maybeBanner();
  if (!resp.ok) throw new Error('HTTP ' + resp.status);
  return resp.json();
}
function wrapDeep(inner, depth){
  const host = document.createElement('span'); host.className = C.meta;
  let root = host.attachShadow({mode: 'open'});
  for (let i = 1; i < depth; i++){ const h = document.createElement('span'); root.appendChild(h); root = h.attachShadow({mode: 'open'}); }
  root.innerHTML = inner; return host;
}
function field(name, inner){
  if (S.fields.includes(name)) return wrapDeep(inner, S.depth);
  const s = document.createElement('span'); s.className = C.meta; s.innerHTML = inner; return s;
}
function cardEl(it){
  const art = document.createElement('article'); art.className = C.card; art.setAttribute('data-testid', 'product-card'); art.dataset.sku = it.sku;
  let body = art; for (let i = 0; i < A.wrap; i++){ const d = document.createElement('div'); d.className = C.cardbody; body.appendChild(d); body = d; }
  const h = document.createElement('h3'); h.className = C.name; h.setAttribute('data-testid', 'name'); h.innerHTML = it.name; body.appendChild(h);
  body.appendChild(field('brand', '<span data-testid="brand">' + it.brand + '</span>'));
  body.appendChild(field('category', '<span data-testid="category">' + it.category + '</span>'));
  const pr = document.createElement('div');
  pr.innerHTML = '<span class="' + C.price + '" data-testid="price"><span class="sr-only">Price: </span>' + esc(it.price) + '</span>' +
    (it.old ? '<s class="' + C.old + '" data-testid="old-price"><span class="sr-only">Was </span>' + esc(it.old) + '</s>' : '');
  body.appendChild(pr);
  body.appendChild(field('stock', '<span class="' + C.badge + '" data-testid="stock-badge">' + esc(it.stock) + '</span>'));
  const b = document.createElement('button'); b.className = C.btn; b.type = 'button'; b.textContent = 'Details'; b.setAttribute('aria-label', 'Details');
  b.onclick = () => openModal(it); body.appendChild(b);
  return art;
}
function showError(msg, retry){
  const e = $('errors'); e.innerHTML = '';
  const d = document.createElement('div'); d.className = C.toast; d.setAttribute('data-testid', 'error-banner'); d.setAttribute('role', 'alert');
  d.append(msg + ' '); const b = document.createElement('button'); b.textContent = 'Retry'; b.type = 'button';
  b.onclick = () => { e.innerHTML = ''; retry(); }; d.appendChild(b); e.appendChild(d);
}
function updateChrome(){
  $('summary').textContent = total === null ? '' : 'Showing ' + Math.min(offset, total) + ' of ' + total + ' products';
  $('end').hidden = !ended; $('empty').hidden = !(ended && total === 0); $('loading').hidden = !loading;
  const slot = $('more-slot'); slot.innerHTML = '';
  const showButton = !ended && !loading && (A.mode === 'button' || (A.mode === 'both' && pages >= A.auto_pages));
  if (showButton){ const b = document.createElement('button'); b.className = C.btn; b.type = 'button'; b.textContent = 'Load more'; b.onclick = loadPage; slot.appendChild(b); }
}
async function loadPage(){
  if (loading || ended) return; loading = true; const gen = generation; updateChrome();
  try {
    const data = await api('/products', {offset, limit: A.page_size, sort: $('sort').value, oos: $('oos').checked ? 1 : 0});
    if (gen !== generation) return;
    const list = $('list'); data.items.forEach(it => list.appendChild(cardEl(it)));
    offset += data.items.length; total = data.total; pages++; ended = data.next === null; loading = false;
    $('errors').innerHTML = ''; updateChrome(); observe();
  } catch (e) {
    if (gen !== generation) return; loading = false; updateChrome();
    showError('Could not load products.', loadPage);
  }
}
function reset(){ generation++; offset = 0; total = null; loading = false; pages = 0; ended = false; $('list').innerHTML = ''; $('errors').innerHTML = ''; loadPage(); }
let io = null;
function observe(){
  if (!(A.mode === 'scroll' || A.mode === 'both')) return;
  if (!io) io = new IntersectionObserver((es) => { if (es.some(x => x.isIntersecting) && !(A.mode === 'both' && pages >= A.auto_pages)) loadPage(); });
  io.unobserve($('sentinel')); io.observe($('sentinel'));
}
$('sort').onchange = reset; $('oos').onchange = reset;
// ---- cookie banner
let bannerFired = new Set();
function banner(){
  if (document.querySelector('[data-testid="cookie-banner"]')) return;
  const d = document.createElement('div'); d.className = C.banner; d.setAttribute('data-testid', 'cookie-banner');
  d.setAttribute('role', 'dialog'); d.setAttribute('aria-label', 'Cookie consent');
  d.innerHTML = '<div><h2>We use cookies</h2><p>Please choose.</p></div>';
  for (const t of ['Accept all', 'Reject all']){ const b = document.createElement('button'); b.type = 'button'; b.textContent = t; b.onclick = () => d.remove(); d.firstChild.appendChild(b); }
  $('overlay-root').appendChild(d);
}
function maybeBanner(){ if (A.cookie.after_requests.includes(requests) && !bannerFired.has(requests)){ bannerFired.add(requests); banner(); } }
A.cookie.times_ms.forEach(t => setTimeout(banner, t));
// ---- detail modal
function openModal(it){
  closeModal();
  const bd = document.createElement('div'); bd.className = C.backdrop; bd.id = 'backdrop';
  const m = document.createElement('div'); m.className = C.modal; m.setAttribute('role', 'dialog'); m.setAttribute('aria-modal', 'true');
  m.setAttribute('aria-label', 'Product details'); m.setAttribute('data-testid', 'detail-modal'); m.dataset.sku = it.sku;
  m.innerHTML = '<button type="button" aria-label="Close" id="close">×</button><h2 data-testid="modal-title">' + it.name + '</h2>' +
    '<div id="vbox" data-testid="variant-area"></div><p>Price: <strong data-testid="modal-price" id="mprice">' + esc(it.price) + '</strong></p><div id="specbox" data-testid="spec-area"></div>';
  bd.appendChild(m); $('overlay-root').appendChild(bd);
  $('close').onclick = closeModal;
  if (it.variants > 0) loadVariants(it);
  loadSpecs(it);
}
function closeModal(){ const b = $('backdrop'); if (b) b.remove(); }
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeModal(); });
async function loadVariants(it){
  const box = $('vbox'); box.setAttribute('aria-busy', 'true'); box.textContent = 'Loading variants…';
  try {
    const data = await api('/products/' + encodeURIComponent(it.sku) + '/variants');
    if (!$('vbox')) return; box.innerHTML = '<label>Variant <select aria-label="Variant" data-testid="variant-select"></select></label>';
    const sel = box.querySelector('select');
    data.variants.forEach(v => { const o = document.createElement('option'); o.value = v.id; o.textContent = v.label + (v.available ? '' : ' (sold out)'); sel.appendChild(o); });
    sel.onchange = async () => {
      const p = $('mprice'); p.setAttribute('aria-busy', 'true'); p.textContent = '…';
      try { const r = await api('/products/' + encodeURIComponent(it.sku) + '/variants/' + encodeURIComponent(sel.value)); p.textContent = r.price; }
      catch (e) { p.textContent = 'Price unavailable'; }
      p.removeAttribute('aria-busy');
    };
  } catch (e) { box.textContent = 'Variants unavailable'; }
  box.removeAttribute('aria-busy');
}
async function loadSpecs(it){
  const box = $('specbox'); box.setAttribute('aria-busy', 'true'); box.innerHTML = '<p data-testid="spec-loading" role="status">Loading specifications…</p>';
  try {
    const data = await api('/products/' + encodeURIComponent(it.sku) + '/specs');
    if (!$('specbox')) return;
    const render = (n) => {
      let h = '<dl data-testid="spec-table" class="' + C.specs + '">';
      data.specs.slice(0, n).forEach(r => { h += '<div class="' + C.row + '" data-testid="spec-row"><dt data-testid="spec-key">' + r[0] + '</dt><dd data-testid="spec-value">' + r[1] + '</dd></div>'; });
      box.innerHTML = h + '</dl>';
      if (n < data.specs.length){ const b = document.createElement('button'); b.type = 'button'; b.textContent = 'Show all specs'; b.onclick = () => render(1e9); box.appendChild(b); }
    };
    render(A.collapse_specs || 1e9); box.removeAttribute('aria-busy');
  } catch (e) {
    box.innerHTML = '<div role="alert" data-testid="spec-error">Could not load specifications. </div>';
    const b = document.createElement('button'); b.type = 'button'; b.textContent = 'Retry'; b.onclick = () => loadSpecs(it); box.firstChild.appendChild(b); box.removeAttribute('aria-busy');
  }
}
$('oos').checked = !A.hide_oos_default; loadPage();
})();
"""


def build_page(st):
    cfg, skin = st.cfg, st.cfg['skin']
    classes = {name: skin['classes'].get(name, 'c-' + name) for name in CLASS_NAMES}
    css = CSS.replace('{', '{{').replace('}', '}}')
    for name in CLASS_NAMES:
        css = css.replace('{{' + name + '}}', classes[name])
    css = css.replace('{{', '{').replace('}}', '}')
    page = PAGE.replace('__CSS__', css)
    for name in CLASS_NAMES:
        page = page.replace(f'__{name}__', classes[name])
    n = skin.get('wrap', 0)
    page = page.replace('__WRAP_OPEN__', '<div>' * n).replace('__WRAP_CLOSE__', '</div>' * n)
    decoy = ''
    if cfg['decoys'] and cfg['products']:
        p = st.relevance[0]
        c = st.card(p)
        decoy = ('<aside data-testid="recently-viewed"><h2>Recently viewed</h2><article data-testid="product-card" data-sku="%s">'
                 '<h3 data-testid="name">%s</h3><span data-testid="price">%s</span></article></aside>' % (c['sku'], c['name'], c['price']))
    page = page.replace('__DECOY__', decoy)
    app = {'classes': classes, 'wrap': n, 'shadow': {'fields': skin['shadow'], 'depth': skin['shadow_depth']},
           'mode': cfg['mode'], 'page_size': cfg['page_size'], 'auto_pages': cfg['auto_pages'], 'prefix': cfg['api_prefix'],
           'nonce': cfg['nonce'], 'hide_oos_default': cfg['hide_oos_default'], 'collapse_specs': cfg['collapse_specs'],
           'cookie': {'times_ms': cfg['cookie']['times_ms'], 'after_requests': cfg['cookie']['after_requests']}}
    return page.replace('__APP__', json.dumps(app)).replace('__JS__', JS)


def make_handler(st):
    page = build_page(st).encode()
    prefix = '/' + st.cfg['api_prefix']

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            pass

        def reply(self, code, body, ctype='application/json'):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header('Content-Type', ctype + '; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == '/':
                return self.reply(200, page, 'text/html')
            if not url.path.startswith(prefix + '/'):
                return self.reply(404, {'error': 'not found'})
            if self.headers.get('X-Nonce') != st.cfg['nonce'] or self.headers.get('Sec-Fetch-Site') != 'same-origin':
                return self.reply(403, {'error': 'forbidden'})
            st.delay()
            parts = url.path[len(prefix):].strip('/').split('/')
            query = parse_qs(url.query)
            if parts == ['products']:
                if st.should_fail():
                    return self.reply(503, {'error': 'unavailable'})
                q = lambda k, d: query.get(k, [d])[0]
                return self.reply(200, st.listing(int(q('offset', 0)), int(q('limit', 10)), q('sort', 'relevance'), q('oos', '0') == '1'))
            product = st.products.get(parts[1]) if len(parts) > 1 and parts[0] == 'products' else None
            if product is None:
                return self.reply(404, {'error': 'unknown product'})
            if parts[2:] == ['specs']:
                if st.should_fail():
                    return self.reply(503, {'error': 'unavailable'})
                rng = random.Random(product['sku'])
                return self.reply(200, {'specs': [[html.escape(k), render_value(v, rng)] for k, v in product['specs']]})
            if parts[2:] == ['variants']:
                return self.reply(200, {'variants': [{'id': v['id'], 'label': v['label'], 'available': v['available']} for v in product['variants']]})
            if len(parts) == 4 and parts[2] == 'variants':
                for v in product['variants']:
                    if v['id'] == parts[3]:
                        return self.reply(200, {'price': fmt_money(v['price_cents'], product['currency'], product['locale'])})
            return self.reply(404, {'error': 'not found'})

    return Handler


def main(config):
    st = State(config)
    server = ThreadingHTTPServer(('127.0.0.1', int(config.get('port', 8000))), make_handler(st))
    server.daemon_threads = True
    print('READY', server.server_address[1], flush=True)
    server.serve_forever()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--config', default=None)
    args = parser.parse_args()
    cfg = json.load(open(args.config)) if args.config else json.load(open(__file__.rsplit('/', 1)[0] + '/config.json'))
    cfg['port'] = args.port
    main(cfg)
