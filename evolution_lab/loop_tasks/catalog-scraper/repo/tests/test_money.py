import pytest

from catalog.money import parse_price


@pytest.mark.parametrize('text,expected', [
    ('$1,234.50', ('USD', 123450)),
    ('$0.99', ('USD', 99)),
    ('1.234,50 €', ('EUR', 123450)),
    ('£1,000', ('GBP', 100000)),
    ('¥1,234', ('JPY', 1234)),
])
def test_parse_price(text, expected):
    assert parse_price(text) == expected


def test_whole_dollars():
    assert parse_price('$12') == ('USD', 1200)
