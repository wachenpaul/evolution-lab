"""Cell values: float (number), str (text), bool, EMPTY, CellError; number display format."""
from __future__ import annotations

import re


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


class _Empty:
    def __repr__(self):
        return 'EMPTY'


EMPTY = _Empty()
DIV0 = CellError('#DIV/0!')
REF = CellError('#REF!')
NAME = CellError('#NAME?')
VALUE = CellError('#VALUE!')
CYCLE = CellError('#CYCLE!')

NUMBER_INPUT = re.compile(r'[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?')


def parse_input_number(text: str):
    if NUMBER_INPUT.fullmatch(text) and text.isascii():
        return float(text)
    return None


def format_number(value: float) -> str:
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return format(value, '.15g')


def to_text(value) -> str:
    """Text form used by display, & and CONCAT."""
    if value is EMPTY:
        return ''
    if type(value) is bool:
        return 'TRUE' if value else 'FALSE'
    if type(value) is float:
        return format_number(value)
    if isinstance(value, CellError):
        return value.code
    return value
