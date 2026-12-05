"""URL validation and normalization. TODO: implement the exact rules of the statement."""


def normalize(text):
    """Returns (normalized, None) or (None, error_code)."""
    text = text.strip()
    if not text.lower().startswith(('http://', 'https://')):
        return None, 'invalid_value'
    return text, None
