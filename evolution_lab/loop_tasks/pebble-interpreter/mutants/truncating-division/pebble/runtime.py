"""Pebble values: int, str, bool, None (nil), list, dict (map), Function, Builtin."""
from __future__ import annotations

from .errors import PebbleError


class Function:
    __slots__ = ('params', 'body', 'env', 'name', 'arity')

    def __init__(self, params, body, env, name):
        self.params, self.body, self.env, self.name = params, body, env, name
        self.arity = len(params)


class Builtin:
    __slots__ = ('name', 'call', 'low', 'high')

    def __init__(self, name, call, low, high):
        self.name, self.call, self.low, self.high = name, call, low, high


def type_name(value) -> str:
    kind = type(value)
    if kind is int:
        return 'int'
    if kind is str:
        return 'string'
    if kind is bool:
        return 'bool'
    if value is None:
        return 'nil'
    if kind is list:
        return 'list'
    if kind is dict:
        return 'map'
    return 'function'


def quote(text: str) -> str:
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\t', '\\t') + '"'


def to_str(value) -> str:
    kind = type(value)
    if kind is str:
        return value
    if kind is int:
        return str(value)
    return _repr(value)


def _repr(value) -> str:
    kind = type(value)
    if kind is str:
        return quote(value)
    if kind is int:
        return str(value)
    if kind is bool:
        return 'true' if value else 'false'
    if value is None:
        return 'nil'
    if kind is list:
        return '[' + ', '.join(_repr(item) for item in value) + ']'
    if kind is dict:
        return '{' + ', '.join(f'{_repr(k)}: {_repr(v)}' for k, v in value.items()) + '}'
    if kind is Function:
        return '<fn>' if value.name is None else f'<fn {value.name}>'
    return f'<builtin {value.name}>'


def equal(a, b) -> bool:
    kind = type(a)
    if kind is not type(b):
        return False
    if kind is list:
        return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    if kind is dict:
        return a.keys() == b.keys() and all(equal(a[key], b[key]) for key in a)
    if kind is Function or kind is Builtin:
        return a is b
    return a == b


def check_key(key, line):
    kind = type(key)
    if kind is not int and kind is not str:
        raise PebbleError('TypeError', f'invalid map key type: {type_name(key)}', line)


def key_repr(key) -> str:
    return _repr(key)


def wrong_arity(expected: str, got: int, line: int):
    return PebbleError('TypeError', f'wrong number of arguments: expected {expected}, got {got}', line)


# builtins ---------------------------------------------------------------------------

def _print(args, line, out):
    out.write(' '.join(to_str(arg) for arg in args) + '\n')
    return None


def _len(args, line, out):
    value = args[0]
    if type(value) in (str, list, dict):
        return len(value)
    raise PebbleError('TypeError', f'len() argument must be string, list or map, got {type_name(value)}', line)


def _str(args, line, out):
    return to_str(args[0])


def _int(args, line, out):
    value = args[0]
    if type(value) is int:
        return value
    if type(value) is str:
        digits = value[1:] if value.startswith('-') else value
        if digits and all('0' <= c <= '9' for c in digits):
            return int(value)
        raise PebbleError('ValueError', f'invalid integer: {quote(value)}', line)
    raise PebbleError('TypeError', f'int() argument must be string or int, got {type_name(value)}', line)


def _type(args, line, out):
    return type_name(args[0])


def _range(args, line, out):
    for arg in args:
        if type(arg) is not int:
            raise PebbleError('TypeError', f'range() arguments must be int, got {type_name(arg)}', line)
    if len(args) == 3 and args[2] == 0:
        raise PebbleError('ValueError', 'range() step must not be zero', line)
    return list(range(*args))


BUILTINS = {
    'print': Builtin('print', _print, 0, None),
    'len': Builtin('len', _len, 1, 1),
    'str': Builtin('str', _str, 1, 1),
    'int': Builtin('int', _int, 1, 1),
    'type': Builtin('type', _type, 1, 1),
    'range': Builtin('range', _range, 1, 3),
}


# methods ----------------------------------------------------------------------------

def _need(name, value, kind, line):
    if type(value) is not kind:
        wanted = {int: 'int', str: 'string', list: 'list'}[kind]
        raise PebbleError('TypeError', f'{name}() argument must be {wanted}, got {type_name(value)}', line)


def _list_method(target, name, args, line):
    if name == 'push':
        target.append(args[0])
        return None
    if name == 'pop':
        if not target:
            raise PebbleError('IndexError', 'pop from empty list', line)
        return target.pop()
    if name == 'insert':
        _need('insert', args[0], int, line)
        target.insert(args[0], args[1])
        return None
    if name == 'contains':
        return any(equal(item, args[0]) for item in target)
    if name == 'index_of':
        for index, item in enumerate(target):
            if equal(item, args[0]):
                return index
        return -1
    if name == 'join':
        _need('join', args[0], str, line)
        if not all(type(item) is str for item in target):
            raise PebbleError('TypeError', 'join() requires a list of strings', line)
        return args[0].join(target)
    if name == 'sort':
        if not (all(type(item) is int for item in target) or all(type(item) is str for item in target)):
            raise PebbleError('TypeError', 'sort() requires all ints or all strings', line)
        target.sort()
        return None
    if name == 'reverse':
        target.reverse()
        return None
    if name == 'copy':
        return list(target)
    raise AssertionError(name)


def _string_method(target, name, args, line):
    if name in ('upper', 'lower'):
        return ''.join((chr(ord(c) - 32) if 'a' <= c <= 'z' else c) if name == 'upper'
                       else (chr(ord(c) + 32) if 'A' <= c <= 'Z' else c) for c in target)
    if name == 'trim':
        return target.strip(' \t\n\r')
    for arg in args:
        _need(name, arg, str, line)
    if name == 'split':
        if args[0] == '':
            raise PebbleError('ValueError', 'split() separator must not be empty', line)
        return target.split(args[0])
    if name == 'find':
        return target.find(args[0])
    if name == 'replace':
        if args[0] == '':
            raise PebbleError('ValueError', 'replace() pattern must not be empty', line)
        return target.replace(args[0], args[1])
    if name == 'starts_with':
        return target.startswith(args[0])
    if name == 'ends_with':
        return target.endswith(args[0])
    if name == 'contains':
        return args[0] in target
    raise AssertionError(name)


def _map_method(target, name, args, line):
    if name == 'keys':
        return list(target)
    if name == 'values':
        return list(target.values())
    check_key(args[0], line)
    key = args[0]
    if name == 'has':
        return key in target
    if name == 'get':
        return target.get(key, args[1])
    if name == 'remove':
        if key not in target:
            raise PebbleError('KeyError', key_repr(key), line)
        return target.pop(key)
    raise AssertionError(name)


METHODS = {
    list: ({'push': 1, 'pop': 0, 'insert': 2, 'contains': 1, 'index_of': 1, 'join': 1, 'sort': 0, 'reverse': 0,
            'copy': 0}, _list_method),
    str: ({'upper': 0, 'lower': 0, 'trim': 0, 'split': 1, 'find': 1, 'replace': 2, 'starts_with': 1,
           'ends_with': 1, 'contains': 1}, _string_method),
    dict: ({'keys': 0, 'values': 0, 'has': 1, 'get': 2, 'remove': 1}, _map_method),
}


def call_method(target, name, args, line):
    entry = METHODS.get(type(target))
    if entry is None or name not in entry[0]:
        raise PebbleError('AttributeError', f'{type_name(target)} has no method {name}', line)
    arity = entry[0][name]
    if len(args) != arity:
        raise wrong_arity(str(arity), len(args), line)
    return entry[1](target, name, args, line)
