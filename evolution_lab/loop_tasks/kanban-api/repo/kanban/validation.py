"""Field validation helpers. Only a few checkers exist so far."""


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


def check_fields(body, spec):
    """spec: iterable of (name, required, nullable, checker); returns [{'field', 'code'}, ...]."""
    problems = []
    for name, required, nullable, checker in spec:
        if name not in body:
            if required:
                problems.append({'field': name, 'code': 'required'})
            continue
        code = checker(body[name])
        if code:
            problems.append({'field': name, 'code': code})
    return problems
