import json
import subprocess
import sys

from conftest import ROOT


def test_one_booking_on_the_dev_site(dev_site, tmp_path):
    config = json.loads((ROOT / 'site' / 'config.json').read_text())
    cat = config['catalog'][0]
    request = {'username': 'demo', 'password': 'demo-pass', 'bookings': [{
        'ref': 'a', 'category': cat['name'], 'service': cat['services'][0]['name'], 'option': cat['services'][0]['options'][0]['name'],
        'date': '2026-03-10', 'time': '10:00', 'name': 'Ada Lovelace', 'email': 'ada@example.com', 'phone': '+4915112345678',
        'notes': '', 'attachment': None}]}
    (tmp_path / 'in.json').write_text(json.dumps(request))
    done = subprocess.run([sys.executable, 'book.py', '--base-url', dev_site, '--input', str(tmp_path / 'in.json'),
                           '--out', str(tmp_path / 'out.json')], cwd=ROOT, capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stderr
    result = json.loads((tmp_path / 'out.json').read_text())['a']
    assert result['status'] == 'booked' and result['code'].startswith('BK-')
