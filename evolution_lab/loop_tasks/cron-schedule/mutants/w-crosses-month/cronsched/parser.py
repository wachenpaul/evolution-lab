"""Parsing and validation of cron expressions."""

from .errors import CronError
from .fields import DAY_OF_MONTH, DAY_OF_WEEK, FIVE, MACROS, SIX


class FieldSpec:
    """Parsed field: plain values plus the special day items."""

    def __init__(self, field, text):
        self.field = field
        self.text = text
        self.values = set()
        self.last_offsets = set()   # day-of-month 'L' (0) and 'L-N'
        self.last_weekday = False   # day-of-month 'LW'
        self.nearest_weekday = set()  # day-of-month 'NW'
        self.last_dows = set()      # day-of-week 'NL'
        self.nth = set()            # day-of-week 'N#k'
        self.star = text.startswith('*') or text == '?'


def _is_digits(text):
    return text != '' and all('0' <= char <= '9' for char in text)


def _value(field, text):
    """Integer value of a number or name, or None for a syntax error."""
    if _is_digits(text):
        return int(text)
    upper = text.upper()
    if field.names and upper in field.names:
        return field.names.index(upper) + field.name_base
    return None


class _ItemError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _check_range(field, *values):
    for value in values:
        if not field.low <= value <= field.high:
            raise _ItemError('out-of-range')


def _parse_special(field, upper, spec):
    """Handle L, LW, L-N, NW, NL and N#k. Return True if the item was special."""
    if field is DAY_OF_MONTH:
        if upper == 'L':
            spec.last_offsets.add(0)
            return True
        if upper == 'LW':
            spec.last_weekday = True
            return True
        if upper.startswith('L-'):
            if not _is_digits(upper[2:]):
                raise _ItemError('syntax')
            offset = int(upper[2:])
            if offset > 30:
                raise _ItemError('out-of-range')
            spec.last_offsets.add(offset)
            return True
        if upper.endswith('W') and len(upper) > 1:
            if not _is_digits(upper[:-1]):
                raise _ItemError('syntax')
            day = int(upper[:-1])
            _check_range(field, day)
            spec.nearest_weekday.add(day)
            return True
        return False
    if field is DAY_OF_WEEK:
        if upper.endswith('L') and len(upper) > 1:
            value = _value(field, upper[:-1])
            if value is None:
                raise _ItemError('syntax')
            _check_range(field, value)
            spec.last_dows.add(value % 7)
            return True
        if '#' in upper:
            day, _, number = upper.partition('#')
            value = _value(field, day)
            if value is None or not _is_digits(number):
                raise _ItemError('syntax')
            _check_range(field, value)
            if not 1 <= int(number) <= 5:
                raise _ItemError('out-of-range')
            spec.nth.add((value % 7, int(number)))
            return True
    return False


def _parse_item(field, item, spec):
    upper = item.upper()
    if _parse_special(field, upper, spec):
        return
    base, slash, step_text = upper.partition('/')
    step = 1
    if slash:
        if not _is_digits(step_text):
            raise _ItemError('syntax')
        step = int(step_text)
    if base == '*':
        start, end = field.low, field.star_high
    elif '-' in base:
        first, _, second = base.partition('-')
        start, end = _value(field, first), _value(field, second)
        if start is None or end is None:
            raise _ItemError('syntax')
        _check_range(field, start, end)
    else:
        start = _value(field, base)
        if start is None:
            raise _ItemError('syntax')
        _check_range(field, start)
        end = field.star_high if slash else start
    if start > end:
        raise _ItemError('reversed-range')
    if not 1 <= step <= field.span:
        raise _ItemError('bad-step')
    for value in range(start, end + 1, step):
        spec.values.add(value % 7 if field is DAY_OF_WEEK else value)


def parse_field(field, text):
    spec = FieldSpec(field, text)
    if text == '?' and field in (DAY_OF_MONTH, DAY_OF_WEEK):
        spec.values.update(range(field.low, field.star_high + 1))
        return spec
    for item in text.split(','):
        try:
            if '?' in item:
                raise _ItemError('syntax')
            _parse_item(field, item, spec)
        except _ItemError as problem:
            raise CronError(field.name, problem.code, item) from None
    return spec


class Schedule:
    def __init__(self, expression, specs):
        self.expression = expression
        self.seconds, self.minutes, self.hours, self.dom, self.months, self.dow = specs
        self.second_list = sorted(self.seconds.values)
        self.minute_list = sorted(self.minutes.values)
        self.hour_list = sorted(self.hours.values)


def parse(expression):
    if not isinstance(expression, str):
        raise TypeError('expression must be a string')
    text = expression.strip(' \t')
    if text.startswith('@'):
        macro = MACROS.get(text.lower())
        if macro is None:
            raise CronError('expression', 'unknown-macro', text)
        text = macro
    parts = [part for part in text.replace('\t', ' ').split(' ') if part]
    if len(parts) == 5:
        specs = [parse_field(SIX[0], '0')] + [parse_field(field, part) for field, part in zip(FIVE, parts)]
    elif len(parts) == 6:
        specs = [parse_field(field, part) for field, part in zip(SIX, parts)]
    else:
        raise CronError('expression', 'field-count', str(len(parts)))
    return Schedule(expression, specs)
