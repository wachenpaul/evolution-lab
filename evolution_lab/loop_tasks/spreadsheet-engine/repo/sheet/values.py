"""Cell values: float (number), str (text), bool, CellError."""
from __future__ import annotations


class CellError:
    __slots__ = ('code',)

    def __init__(self, code: str):
        self.code = code

    def __eq__(self, other):
        return isinstance(other, CellError) and other.code == self.code

    def __hash__(self):
        return hash(self.code)

    def __str__(self):
        return self.code

    def __repr__(self):
        return f'CellError({self.code!r})'


DIV0 = CellError('#DIV/0!')
REF = CellError('#REF!')
NAME = CellError('#NAME?')
VALUE = CellError('#VALUE!')
CYCLE = CellError('#CYCLE!')


def format_number(value: float) -> str:
    # FIXME: does not follow the display rules of the statement
    return '%g' % value


def to_text(value) -> str:
    if value is None:
        return ''
    if type(value) is bool:
        return 'TRUE' if value else 'FALSE'
    if type(value) is float:
        return format_number(value)
    if isinstance(value, CellError):
        return value.code
    return value
