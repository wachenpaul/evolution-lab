import argparse
import json
from pathlib import Path

from .dashboard import run_audit


def main(argv=None):
    parser = argparse.ArgumentParser(description='Audit the users of the admin dashboard and write a report.')
    parser.add_argument('--base-url', required=True)
    parser.add_argument('--criteria', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    data = json.loads(Path(args.criteria).read_text(encoding='utf-8'))
    report = run_audit(args.base_url, data['username'], data['password'], data['criteria'])
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')
    return 0
