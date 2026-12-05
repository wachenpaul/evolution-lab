"""Field validation helpers producing the error lists of the API specification."""
import calendar
import re


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def string(low, high):
    def check(value):
        if not isinstance(value, str):
            return 'wrong_type'
        if len(value) < low:
            return 'too_short'
        return 'too_long' if len(value) > high else None
    return check


def integer(low, high):
    def check(value):
        if not is_int(value):
            return 'wrong_type'
        return 'out_of_range' if value < low or value > high else None
    return check


def enum(*allowed):
    def check(value):
        if not isinstance(value, str):
            return 'wrong_type'
        return None if value in allowed else 'invalid_value'
    return check


def labels(value):
    if not isinstance(value, list):
        return 'wrong_type'
    if len(value) > 5:
        return 'too_long'
    for item in value:
        if not isinstance(item, str) or not 1 <= len(item) <= 20:
            return 'invalid_value'
    return 'invalid_value' if len(set(value)) != len(value) else None


def date(value):
    if not isinstance(value, str):
        return 'wrong_type'
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return 'invalid_value'
    year, month, day = int(value[:4]), int(value[5:7]), int(value[8:])
    if year < 1 or not 1 <= month <= 12 or not 1 <= day <= calendar.monthrange(year, month)[1]:
        return 'invalid_value'
    return None


def username(value):
    code = string(3, 20)(value)
    if code:
        return code
    return None if re.fullmatch(r'[a-z0-9_]+', value) else 'invalid_value'


def check_fields(body, spec):
    """spec: iterable of (name, required, nullable, checker); returns [{'field', 'code'}, ...]."""
    problems = []
    for name, required, nullable, checker in spec:
        value = body.get(name)
        if name not in body or (value is None and required):
            if required:
                problems.append({'field': name, 'code': 'required'})
        elif value is None:
            if not nullable:
                problems.append({'field': name, 'code': 'wrong_type'})
        else:
            code = checker(value)
            if code:
                problems.append({'field': name, 'code': code})
    known = {item[0] for item in spec}
    problems.extend({'field': name, 'code': 'unknown_field'} for name in sorted(set(body) - known))
    return problems
