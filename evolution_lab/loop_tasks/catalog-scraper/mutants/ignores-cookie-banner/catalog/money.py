"""Parsing of displayed prices into (ISO currency, minor units)."""
import re

PREFIX = {'$': 'USD', 'CA$': 'CAD', 'A$': 'AUD', '£': 'GBP', '€': 'EUR', 'CHF': 'CHF', 'R$': 'BRL', '¥': 'JPY',
          '₹': 'INR'}
SUFFIX = {'€': 'EUR', 'kr': 'SEK'}
PATTERN = re.compile(r'(CA\$|A\$|R\$|CHF|[$£€¥₹])?\s*(\d(?:[\d.,\s’  ]*\d)?)\s*(€|kr)?')


def parse_price(text):
    """Return (currency, amount in minor units) for a displayed price."""
    match = PATTERN.search(text.replace(' ', ' '))
    if not match:
        raise ValueError(f'unsupported price format: {text!r}')
    prefix, number, suffix = match.groups()
    currency = PREFIX.get(prefix) if prefix else SUFFIX.get(suffix)
    if currency is None:
        raise ValueError(f'unknown currency in {text!r}')
    decimals = re.search(r'[.,](\d\d)$', number)
    digits = re.sub(r'\D', '', number)
    if currency == 'JPY':
        return currency, int(digits)
    if decimals:
        return currency, int(digits)
    return currency, int(digits) * 100
