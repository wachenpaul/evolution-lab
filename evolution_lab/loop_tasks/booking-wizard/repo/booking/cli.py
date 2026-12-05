import argparse
import json
from pathlib import Path

from .wizard import make_bookings


def main(argv=None):
    parser = argparse.ArgumentParser(description='Make all bookings of a request file through the web wizard.')
    parser.add_argument('--base-url', required=True)
    parser.add_argument('--input', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    data = json.loads(Path(args.input).read_text(encoding='utf-8'))
    results = make_bookings(args.base_url, data['username'], data['password'], data['bookings'])
    Path(args.out).write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding='utf-8')
    return 0
