"""Parsing of displayed prices into (ISO currency, minor units). Only a first draft: see the statement for all formats."""
import re


def parse_price(text):
    """Return (currency, amount in minor units) for a displayed price such as "$1,234.50"."""
    match = re.search(r'\$\s*([\d,]+)\.(\d\d)', text)
    if not match:
        raise ValueError(f'unsupported price format: {text!r}')
    return 'USD', int(match.group(1).replace(',', '')) * 100 + int(match.group(2))
