"""Amounts: parsing numbers, commodity precision and formatting."""

from decimal import Decimal, InvalidOperation


def parse_number(text):
    """Parse '-1,234.50' -> (Decimal('-1234.50'), 2), or None if malformed."""
    cleaned = text.replace(',', '')
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    places = len(cleaned.partition('.')[2])
    return value, places


def is_commodity(text):
    return text.isalpha() and text.isupper()


def display(value, commodity, precisions):
    # TODO: round to the commodity's display precision (see the statement).
    return f'{value} {commodity}'


def format_amounts(amounts, precisions, formatter=display):
    """'0' or the non-zero commodities sorted by name, as a list of strings."""
    parts = [formatter(amounts[commodity], commodity, precisions)
             for commodity in sorted(amounts) if amounts[commodity] != 0]
    return parts or ['0']
