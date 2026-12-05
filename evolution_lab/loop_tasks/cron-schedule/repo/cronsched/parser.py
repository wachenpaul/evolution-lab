"""Parsing of cron expressions.

Status: numbers, names, ranges, steps, '*' and lists work for the five
classic fields.  Missing: the seconds field, '?', L, W, #, most macros,
the specified error messages and their order.
"""

from .errors import CronError
from .fields import FIVE, MACROS


class FieldSpec:
    def __init__(self, field, text):
        self.field = field
        self.text = text
        self.values = set()


def _value(field, text):
    if text.isdigit():
        return int(text)
    if text in field.names:
        return field.names.index(text) + field.name_base
    raise CronError(f'bad value {text!r} in {field.name}')


def parse_field(field, text):
    spec = FieldSpec(field, text)
    for item in text.split(','):
        base, _, step = item.partition('/')
        step = int(step) if step else 1
        if base == '*':
            start, end = field.low, field.star_high
        elif '-' in base:
            first, _, second = base.partition('-')
            start, end = _value(field, first), _value(field, second)
        else:
            start = end = _value(field, base)
        if start < field.low or end > field.high:
            raise CronError(f'{field.name} out of range: {item}')
        spec.values.update(value % 7 if field.name == 'day-of-week' else value
                           for value in range(start, end + 1, step))
    return spec


class Schedule:
    def __init__(self, expression, specs):
        self.expression = expression
        self.minutes, self.hours, self.dom, self.months, self.dow = specs


def parse(expression):
    text = expression.strip()
    if text in ('@daily', '@hourly'):
        text = MACROS[text]
    parts = text.split()
    if len(parts) != 5:
        raise CronError(f'expected 5 fields, got {len(parts)}')
    return Schedule(expression, [parse_field(field, part) for field, part in zip(FIVE, parts)])
