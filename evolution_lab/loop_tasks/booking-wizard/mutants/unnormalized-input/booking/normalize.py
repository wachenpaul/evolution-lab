"""Normalization of the values of a booking request before they are typed into the form. First draft."""


def normalize_name(name):
    return name.strip()


def normalize_email(email):
    return email.strip()


def normalize_phone(phone, country_code):
    """country_code is the code shown in the form's phone hint, for example '+49'."""
    return phone.replace(' ', '')


def normalize_notes(notes):
    return notes
