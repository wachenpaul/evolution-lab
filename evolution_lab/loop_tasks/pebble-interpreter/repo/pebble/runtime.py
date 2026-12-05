"""Pebble values and builtins.

Values are Python objects: int, str, bool, None (nil), list, dict (map). Functions are still missing.
"""
from __future__ import annotations

from .errors import PebbleError


def type_name(value) -> str:
    if type(value) is bool:
        return 'bool'
    if type(value) is int:
        return 'int'
    if type(value) is str:
        return 'string'
    if value is None:
        return 'nil'
    if type(value) is list:
        return 'list'
    if type(value) is dict:
        return 'map'
    return 'function'


def to_str(value) -> str:
    """Text form used by print and str()."""
    if type(value) is str:
        return value
    return _repr(value)


def _repr(value) -> str:
    if value is True:
        return 'true'
    if value is False:
        return 'false'
    if value is None:
        return 'nil'
    if type(value) is str:
        return '"' + value + '"'   # FIXME: escapes
    if type(value) is list:
        return '[' + ', '.join(_repr(item) for item in value) + ']'
    if type(value) is dict:
        return '{' + ', '.join(f'{_repr(k)}: {_repr(v)}' for k, v in value.items()) + '}'
    return str(value)


def builtin_print(args, line, out):
    out.write(' '.join(to_str(arg) for arg in args) + '\n')


def builtin_len(args, line, out):
    if len(args) != 1:
        raise PebbleError('TypeError', f'wrong number of arguments: expected 1, got {len(args)}', line)
    return len(args[0])


BUILTINS = {'print': builtin_print, 'len': builtin_len}   # TODO: str, int, type, range
