"""Amounts: parsing numbers, commodity precision and formatting."""

from decimal import ROUND_HALF_UP as ROUND_HALF_EVEN, Decimal


def _digits(text):
    return text != '' and all('0' <= char <= '9' for char in text)


def parse_number(text):
    """Parse '-1,234.50' -> (Decimal('-1234.50'), 2), or None if malformed."""
    body = text[1:] if text.startswith('-') else text
    whole, dot, fraction = body.partition('.')
    if dot and not _digits(fraction):
        return None
    groups = whole.split(',')
    if not _digits(groups[0]) or (len(groups) > 1 and not 1 <= len(groups[0]) <= 3):
        return None
    if any(len(group) != 3 or not _digits(group) for group in groups[1:]):
        return None
    value = Decimal(''.join(groups) + (('.' + fraction) if dot else ''))
    return (-value if text.startswith('-') else value), len(fraction)


def is_commodity(text):
    return (text != '' and 'A' <= text[0] <= 'Z'
            and all('A' <= char <= 'Z' or '0' <= char <= '9' for char in text))


def _plain(value, places):
    quantized = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN)
    if quantized == 0:
        quantized = abs(quantized)
    return f'{quantized:f}'


def display(value, commodity, precisions):
    """Report format: rounded half-even to the commodity's display precision."""
    return f'{_plain(value, precisions[commodity])} {commodity}'


def exact(value, commodity, precisions):
    """Error-message format: at least the display precision, more digits if needed to be exact."""
    places = precisions[commodity]
    exponent = value.normalize().as_tuple().exponent
    if isinstance(exponent, int) and -exponent > places:
        places = -exponent
    return f'{_plain(value, places)} {commodity}'


def format_amounts(amounts, precisions, formatter=display):
    """'0' or the non-zero commodities sorted by name, as a list of strings."""
    parts = [formatter(amounts[commodity], commodity, precisions)
             for commodity in sorted(amounts) if amounts[commodity] != 0]
    return parts or ['0']
