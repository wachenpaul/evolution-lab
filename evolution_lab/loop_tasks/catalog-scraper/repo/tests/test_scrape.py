import json
import subprocess
import sys

from conftest import ROOT


def test_dev_site_end_to_end(dev_site, tmp_path):
    out = tmp_path / 'result.json'
    done = subprocess.run([sys.executable, 'scrape.py', '--base-url', dev_site, '--out', str(out)], cwd=ROOT,
                          capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stderr
    products = json.loads(out.read_text(encoding='utf-8'))
    config = json.loads((ROOT / 'site' / 'config.json').read_text(encoding='utf-8'))
    assert [p['sku'] for p in products] == sorted(p['sku'] for p in config['products'])
    first = products[0]
    assert set(first) == {'sku', 'name', 'brand', 'category', 'currency', 'price_cents', 'list_price_cents', 'availability',
                          'stock_left', 'variants', 'specs'}
    assert isinstance(first['price_cents'], int) and isinstance(first['specs'], dict)
