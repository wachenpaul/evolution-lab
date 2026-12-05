import json
import subprocess
import sys

from conftest import ROOT


def test_report_for_one_role_on_the_dev_site(dev_site, tmp_path):
    criteria = {'username': 'auditor', 'password': 'audit-pass', 'criteria': {
        'roles': ['billing'], 'statuses': None, 'inactive_days': None, 'mfa_enabled': None, 'api_key_created_by_other': None}}
    (tmp_path / 'c.json').write_text(json.dumps(criteria))
    done = subprocess.run([sys.executable, 'audit.py', '--base-url', dev_site, '--criteria', str(tmp_path / 'c.json'),
                           '--out', str(tmp_path / 'audit.json')], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr
    report = json.loads((tmp_path / 'audit.json').read_text(encoding='utf-8'))
    config = json.loads((ROOT / 'site' / 'config.json').read_text(encoding='utf-8'))
    assert report['as_of'] == config['as_of']
    assert report['total_users'] == len(config['users'])
    assert [m['id'] for m in report['matches']] == sorted(u['id'] for u in config['users'] if u['role'] == 'billing')
