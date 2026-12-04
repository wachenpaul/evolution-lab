"""Reviewed reference executable for the synthetic coding contracts."""

from decimal import Decimal, ROUND_HALF_UP
import json
import sys
from unicodedata import normalize


def tags(values):
    cleaned = (normalize('NFC', value.strip().casefold()) for value in values)
    return list(dict.fromkeys(value for value in cleaned if value))


def invoice(example):
    subtotal = 0
    for quantity, cents, discount_bp in example['lines']:
        discounted = Decimal(quantity * cents) * (1 - Decimal(discount_bp) / 10_000)
        subtotal += int(discounted.to_integral_value(rounding=ROUND_HALF_UP))
    threshold = example['free_shipping_threshold']
    return subtotal if threshold is not None and subtotal >= threshold else subtotal + example['shipping']


if __name__ == '__main__':
    request = json.loads(sys.stdin.buffer.read(16_384))
    process = {'normalize-tags': tags, 'invoice-calculator': invoice}[request['family']]
    print(json.dumps([process(example) for example in request['examples']], ensure_ascii=True))
