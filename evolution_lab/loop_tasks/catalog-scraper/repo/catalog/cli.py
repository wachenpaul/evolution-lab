import argparse
import json
from pathlib import Path

from .scraper import scrape_catalog


def main(argv=None):
    parser = argparse.ArgumentParser(description='Extract the whole product catalog of the shop as JSON.')
    parser.add_argument('--base-url', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    products = scrape_catalog(args.base_url)
    Path(args.out).write_text(json.dumps(products, ensure_ascii=False, indent=1), encoding='utf-8')
    return 0
