"""Naive price parsing: decides the decimal separator by currency symbol only."""
import re


def parse_price(text):
    text = text.replace('\u00a0', ' ')
    if '\u20ac' in text:
        currency, number = 'EUR', text.replace('\u20ac', '').strip().replace('.', '').replace(',', '.')
    elif '\u00a3' in text:
        currency, number = 'GBP', text.replace('\u00a3', '').replace(',', '')
    elif '\u00a5' in text:
        currency, number = 'JPY', text.replace('\u00a5', '').replace(',', '')
    elif 'CHF' in text:
        currency, number = 'CHF', text.replace('CHF', '').replace('\u2019', '').strip()
    else:
        currency, number = 'USD', re.sub(r'[^\d.,]', '', text).replace(',', '')
    number = re.sub(r'[^\d.]', '', number)
    return currency, int(round(float(number) * 100))
