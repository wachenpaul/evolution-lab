"""Normalization of the values of a booking request before they are typed into the form."""


def normalize_name(name):
    return ' '.join(name.split())


def normalize_email(email):
    return email.strip().lower()


def normalize_phone(phone, country_code):
    """country_code is the code shown in the form's phone hint, for example '+49'."""
    digits = ''.join(ch for ch in phone if ch not in ' -.()\t')
    if digits.startswith('00'):
        return '+' + digits[2:]
    if digits.startswith('0'):
        return country_code + digits[1:]
    return digits if digits.startswith('+') else '+' + digits


def normalize_notes(notes):
    return notes.strip()[:200]
