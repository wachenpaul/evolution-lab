"""Entry point: python audit.py --base-url URL --criteria criteria.json --out audit.json"""
from audit.cli import main

if __name__ == '__main__':
    raise SystemExit(main())
