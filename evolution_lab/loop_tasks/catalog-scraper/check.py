"""Hidden check for catalog-scraper: builds hidden shop variants and the expected normalized output."""
import json
from pathlib import Path
import random

HERE = Path(__file__).resolve().parent
NB = ' '
LOCALES = [('USD', 'en-US'), ('CAD', 'en-CA'), ('AUD', 'en-AU'), ('GBP', 'en-GB'), ('EUR', 'de-DE'), ('EUR', 'fr-FR'),
           ('EUR', 'nl-NL'), ('CHF', 'de-CH'), ('SEK', 'sv-SE'), ('BRL', 'pt-BR'), ('JPY', 'ja-JP'), ('INR', 'en-IN')]
FIRST = ['Aero', 'Terra', 'Nova', 'Vista', 'Bolt', 'Luna', 'Orbit', 'Pixel', 'Ember', 'Nimbus', 'Quartz', 'Zenith', 'Fjord']
SECOND = ['Backpack', 'Kettle', 'Lamp', 'Headphones', 'Router', 'Blender', 'Jacket', 'Desk', 'Monitor', 'Sneakers',
          'Thermos', 'Speaker', 'Toaster', 'Tent']
SUFFIX = ['', '', '', ' Pro', ' Mini', ' 2000', ' Café Edition', ' – Deluxe', ' "Classic"', ' & Co', ' Größe L', " Kid's", ' <Lite>']
BRANDS = ['Northwind', 'Müller & Söhne', 'Acme Co.', "O'Neil", 'Zeta', '大和', 'Fjällräven', 'Bell+Howell']
CATEGORIES = ['Outdoor', 'Kitchen', 'Audio', 'Home Office', 'Footwear', 'Lighting', 'Networking & IT']
COLORS = ['Red', 'Blue', 'Black', 'Sand', 'Forest', 'Slate']
SIZES = ['S', 'M', 'L', 'XL', '128 GB', '256 GB', '1 TB', '2 L']
MATERIALS = ['Aluminium', 'Recycled PET', 'Stainless steel', 'Beech wood', 'ABS plastic', 'Merino wool']
SPECS = [
    ('Weight', lambda r: f'{r.choice([0.4, 1.2, 2.75, 10, 12.5])}{r.choice([" ", NB])}kg'),
    ('Dimensions', lambda r: f'{r.randint(10, 90)} × {r.randint(5, 60)} × {r.randint(2, 40)} cm'),
    ('Material', lambda r: r.choice(MATERIALS)), ('Warranty', lambda r: f'{r.choice([12, 24, 36])} months'),
    ('Battery', lambda r: f'{r.randint(18, 90) * 100} mAh'), ('Power', lambda r: f'{r.randint(5, 120)} W'),
    ('Coverage area', lambda r: f'{r.randint(10, 90)} m²'), ('Country of origin', lambda r: r.choice(['Portugal', 'Vietnam', 'Germany', "Côte d'Ivoire"])),
    ('Certifications', lambda r: r.choice(['CE, RoHS', 'CE', 'UL, FCC, CE'])), ('Wireless', lambda r: r.choice(['Yes', 'No'])),
    ('Noise level', lambda r: f'{r.randint(20, 60)} dB(A)'), ('Model year', lambda r: str(r.randint(2019, 2026))),
    ('Care instructions', lambda r: 'Hand wash only, do not tumble dry'), ('Included', lambda r: r.choice(['Charger, case', 'Manual'])),
]
FIELDS = ['sku', 'name', 'brand', 'category', 'currency', 'price_cents', 'list_price_cents', 'availability', 'stock_left', 'variants', 'specs']


def collapse(text):
    return ' '.join(text.split())


def gen_product(rng, sku, locale=None, force=None):
    cur, loc = locale or rng.choice(LOCALES)
    name = rng.choice(FIRST) + ' ' + rng.choice(SECOND) + rng.choice(SUFFIX)
    if rng.random() < 0.06:
        name = name.replace(' ', '  ', 1) + ' '
    if cur == 'JPY':
        price = rng.randint(80, 2_500_000)
    else:
        price = rng.choice([rng.randint(99, 9_999), rng.randint(1_000, 99_999), rng.randint(100_000, 12_345_678)])
        if rng.random() < 0.25:
            price = max(100, price // 100 * 100)
    availability = rng.choices(['in_stock', 'low_stock', 'out_of_stock', 'preorder'], [60, 12, 18, 10])[0]
    if force:
        availability = force
    unit = 1 if cur == 'JPY' else 100
    list_price = None
    if rng.random() < 0.3:
        list_price = price + max(unit, int(price * rng.uniform(0.1, 0.6)) // unit * unit)
    variants = []
    if rng.random() < 0.6:
        labels = set()
        while len(labels) < rng.randint(2, 5):
            labels.add(rng.choice(COLORS) + ' / ' + rng.choice(SIZES))
        for index, label in enumerate(sorted(labels, key=lambda _: rng.random())):
            delta = 0 if index == 0 else rng.randint(1, 20) * unit * rng.choice([1, 5, 10])
            variants.append({'id': f'v{rng.randint(100, 999)}{index}', 'label': label, 'price_cents': price + delta,
                             'available': rng.random() < 0.7})
    keys = rng.sample(SPECS, rng.randint(3, 9))
    return {'sku': sku, 'name': name, 'brand': rng.choice(BRANDS), 'category': rng.choice(CATEGORIES), 'locale': loc, 'currency': cur,
            'price_cents': price, 'list_price_cents': list_price, 'availability': availability,
            'stock_left': rng.randint(1, 9) if availability == 'low_stock' else None, 'variants': variants,
            'specs': [[key, make(rng)] for key, make in keys]}


def expected_product(p):
    return {'sku': p['sku'], 'name': collapse(p['name']), 'brand': p['brand'], 'category': p['category'], 'currency': p['currency'],
            'price_cents': p['price_cents'], 'list_price_cents': p['list_price_cents'], 'availability': p['availability'],
            'stock_left': p['stock_left'],
            'variants': [{'label': v['label'], 'price_cents': v['price_cents'], 'available': v['available']} for v in p['variants']],
            'specs': {k: collapse(v) for k, v in p['specs']}}


def gen_catalog(rng, count, **kw):
    skus = set()
    while len(skus) < count:
        skus.add('NW-%05d' % rng.randint(0, 99999))
    skus = list(skus)
    rng.shuffle(skus)
    return [gen_product(rng, sku, **kw) for sku in skus]


def make_case(rng, name, count, mode='button', page_size=6, delay=(20, 250), fail=0.0, hide_oos=True, cookie=None,
              shadow=('brand', 'stock'), depth=1, wrap=0, decoys=False, collapse_specs=4, locale=None, products=None, **extra):
    products = products if products is not None else gen_catalog(rng, count, locale=locale)
    classes = {n: ''.join(rng.choice('abcdefghjkmnpqrstuvwxyz') for _ in range(rng.randint(5, 9))) for n in
               ['page', 'toolbar', 'list', 'card', 'cardbody', 'name', 'price', 'old', 'badge', 'btn', 'modal', 'backdrop', 'banner',
                'specs', 'row', 'meta', 'end', 'status', 'toast']}
    config = {'products': products, 'mode': mode, 'page_size': page_size, 'delay_ms': list(delay), 'fail_rate': fail,
              'hide_oos_default': hide_oos, 'cookie': cookie or {'times_ms': [], 'after_requests': []}, 'collapse_specs': collapse_specs,
              'api_prefix': 'x' + ''.join(rng.choice('0123456789abcdef') for _ in range(8)), 'nonce': '%016x' % rng.getrandbits(64),
              'seed': rng.randint(1, 10 ** 9), 'decoys': decoys,
              'skin': {'classes': classes, 'wrap': wrap, 'shadow': list(shadow), 'shadow_depth': depth}}
    config.update(extra)
    return config, sorted((expected_product(p) for p in products), key=lambda e: e['sku'])


def build(rng):
    server = (HERE / 'repo' / 'site' / 'server.py').read_bytes()
    assets, cases, expected = {'server.py': server}, [], {}

    def add(name, **kw):
        config, exp = make_case(rng, name, **kw)
        assets[f'variants/{name}.json'] = json.dumps(config).encode()
        cases.append({'name': name, 'variant': f'variants/{name}.json'})
        expected[name] = exp

    banner_early = lambda: {'times_ms': [rng.randint(100, 900)], 'after_requests': []}
    for i in range(4):
        add(f'button-mode-{i}', count=[1, 5, 9, 14][i], mode='button', page_size=[6, 6, 4, 5][i])
    add('button-page-size-one', count=6, mode='button', page_size=1, delay=(10, 80))
    add('button-exact-multiple-of-page-size', count=12, mode='button', page_size=6)
    add('button-single-page-exact-fit', count=7, mode='button', page_size=7)
    for i in range(4):
        add(f'scroll-mode-{i}', count=[3, 8, 12, 16][i], mode='scroll', page_size=[4, 3, 5, 6][i], delay=(20, 300))
    add('scroll-mode-tiny-pages', count=9, mode='scroll', page_size=2, delay=(10, 120))
    for i in range(3):
        add(f'button-and-scroll-{i}', count=[10, 14, 9][i], mode='both', page_size=[3, 4, 2][i])
    add('empty-catalog', count=0, mode=rng.choice(['button', 'scroll', 'both']))
    only_oos = [gen_product(rng, 'NW-%05d' % (100 + i), force='out_of_stock') for i in range(4)]
    add('all-products-out-of-stock-hidden-by-default', count=0, products=only_oos, mode='button', page_size=3, hide_oos=True)
    add('out-of-stock-shown-by-default', count=10, mode='scroll', page_size=4, hide_oos=False)
    add('out-of-stock-hidden-by-default-scroll', count=11, mode='scroll', page_size=4, hide_oos=True)
    for i in range(3):
        add(f'cookie-banner-early-{i}', count=[5, 8, 6][i], mode=['button', 'scroll', 'both'][i], page_size=3, cookie=banner_early())
    add('cookie-banner-repeats', count=9, mode='button', page_size=3, cookie={'times_ms': [rng.randint(200, 700)], 'after_requests': [3, 6, 9]})
    add('cookie-banner-late-while-modal-open', count=6, mode='button', page_size=3,
        cookie={'times_ms': [rng.randint(1500, 3000)], 'after_requests': [rng.randint(5, 9), rng.randint(10, 14)]})
    for i in range(2):
        add(f'transient-server-errors-{i}', count=[8, 6][i], mode=['button', 'scroll'][i], page_size=3, fail=0.35, delay=(10, 150))
    add('slow-network', count=5, mode='button', page_size=3, delay=(500, 1400))
    add('nested-shadow-dom', count=7, mode='button', page_size=4, shadow=('brand', 'stock', 'category'), depth=3)
    add('no-shadow-dom-deep-nesting', count=6, mode='button', page_size=4, shadow=(), wrap=6)
    add('all-fields-in-shadow-dom', count=6, mode='both', page_size=3, shadow=('brand', 'stock', 'category'), depth=2, wrap=3)
    add('recently-viewed-decoys', count=7, mode='button', page_size=4, decoys=True, wrap=2)
    add('all-specs-visible-no-collapse', count=6, mode='button', page_size=4, collapse_specs=0)
    add('specs-collapsed-after-two-rows', count=6, mode='scroll', page_size=3, collapse_specs=2)
    for i, (cur, loc) in enumerate([('EUR', 'fr-FR'), ('INR', 'en-IN'), ('JPY', 'ja-JP'), ('CHF', 'de-CH'), ('BRL', 'pt-BR'), ('SEK', 'sv-SE')]):
        add(f'locale-focus-{i}', count=6, mode='button', page_size=3, locale=(cur, loc), delay=(10, 150))
    add('mixed-everything', count=18, mode='both', page_size=5, fail=0.2, delay=(20, 200), depth=2, wrap=2, decoys=True,
        cookie={'times_ms': [rng.randint(200, 800)], 'after_requests': [4, 9, 13]}, hide_oos=rng.choice([True, False]))
    add('large-catalog-fast', count=42, mode='scroll', page_size=10, delay=(5, 40), hide_oos=False)
    return cases, expected, assets


def same(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return list(sorted(a)) == list(sorted(b)) and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def compare(case, observation, expected):
    if observation.get('timed_out'):
        return 'timeout: the script did not finish within the time limit'
    if observation.get('exit_code') != 0:
        return f'crash: exit code {observation.get("exit_code")}; {str(observation.get("stderr", ""))[-160:]}'
    out = observation.get('output')
    if out is None:
        return f'no-output: {observation.get("problem", "result file missing")}'
    if not isinstance(out, list) or not all(isinstance(x, dict) for x in out):
        return 'bad-schema: top level must be a list of objects'
    want = {e['sku']: e for e in expected}
    got = {}
    for item in out:
        if item.get('sku') in got:
            return 'duplicates: a sku appears more than once'
        got[item.get('sku')] = item
    missing, extra = sorted(set(want) - set(got)), sorted(set(got) - set(want))
    problems = []
    if missing:
        problems.append(f'missing-products: {len(missing)} of {len(want)} products missing (first {missing[0]})')
    if extra:
        problems.append(f'extra-products: {len(extra)} unexpected products')
    if problems:
        return problems[0] if len(problems) == 1 else problems[0] + '; ' + problems[1]
    fields, bad = set(), 0
    for sku, exp in want.items():
        item = got[sku]
        if set(item) != set(exp):
            fields.add('schema')
        diff = [f for f in FIELDS if not same(item.get(f), exp[f])]
        fields.update(diff)
        bad += bool(diff) or set(item) != set(exp)
    if fields:
        return f'mismatch-{"+".join(sorted(fields))}: {bad} of {len(want)} products differ'
    if [x['sku'] for x in out] != sorted(want):
        return 'wrong-order: products are not sorted by sku ascending'
    return None
