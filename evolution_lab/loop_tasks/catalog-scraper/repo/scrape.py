"""Entry point: python scrape.py --base-url http://127.0.0.1:8000 --out result.json"""
from catalog.cli import main

if __name__ == '__main__':
    raise SystemExit(main())
