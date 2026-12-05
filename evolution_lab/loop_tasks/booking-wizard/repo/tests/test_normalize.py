import pytest

from booking.normalize import normalize_email, normalize_name, normalize_notes, normalize_phone


def test_name_collapses_whitespace():
    assert normalize_name('  Anna   Maria  Schmidt ') == 'Anna Maria Schmidt'


def test_email_lowercase_and_trim():
    assert normalize_email('  Anna.Schmidt@Example.COM ') == 'anna.schmidt@example.com'


@pytest.mark.parametrize('raw,expected', [
    ('+49 151 234.5678', '+491512345678'),
    ('(0151) 234-5678', '+491512345678'),
    ('0049 151 2345678', '+491512345678'),
    ('0151 2345678', '+491512345678'),
])
def test_phone(raw, expected):
    assert normalize_phone(raw, '+49') == expected


def test_notes_are_trimmed_and_limited():
    assert normalize_notes('  hello  ') == 'hello'
    assert len(normalize_notes('x' * 300)) == 200
