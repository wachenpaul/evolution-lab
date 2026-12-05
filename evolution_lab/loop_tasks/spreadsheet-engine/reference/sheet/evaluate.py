"""Formula evaluation. ``lookup(row, col)`` returns the current value of a cell (EMPTY if empty)."""
from __future__ import annotations

import decimal
import math

from .formula import Node
from .values import DIV0, EMPTY, NAME, REF, VALUE, CellError, to_text

_CONTEXT = decimal.Context(prec=400, rounding=decimal.ROUND_HALF_UP, Emax=10 ** 6, Emin=-10 ** 6)


def evaluate_formula(node: Node, lookup):
    value = Evaluator(lookup).eval(node)
    return 0.0 if value is EMPTY else value


def range_cells(node: Node):
    first, second = node.value
    top, bottom = sorted((first.row, second.row))
    left, right = sorted((first.col, second.col))
    for row in range(top, bottom + 1):
        for col in range(left, right + 1):
            yield row, col


def finite(x: float):
    return x if math.isfinite(x) else VALUE


def to_number(value):
    """float, or a CellError."""
    kind = type(value)
    if kind is float:
        return value
    if kind is bool:
        return 1.0 if value else 0.0
    if value is EMPTY:
        return 0.0
    if isinstance(value, CellError):
        return value
    return VALUE


def to_bool(value):
    kind = type(value)
    if kind is bool:
        return value
    if kind is float:
        return value != 0
    if value is EMPTY:
        return False
    if isinstance(value, CellError):
        return value
    return VALUE


def _rank(value):
    kind = type(value)
    return 0 if kind is float else (1 if kind is str else 2)


def compare(op, a, b):
    if a is EMPTY and b is EMPTY:
        a = b = 0.0
    elif a is EMPTY:
        a = {0: 0.0, 1: '', 2: False}[_rank(b)]
    elif b is EMPTY:
        b = {0: 0.0, 1: '', 2: False}[_rank(a)]
    ra, rb = _rank(a), _rank(b)
    if ra != rb:
        order = -1 if ra < rb else 1
    else:
        if ra == 1:
            a, b = a.lower(), b.lower()
        order = 0 if a == b else (-1 if a < b else 1)
    return {'=': order == 0, '<>': order != 0, '<': order < 0, '<=': order <= 0, '>': order > 0,
            '>=': order >= 0}[op]


def round_half_away(x: float, digits: float) -> float:
    places = int(digits)  # toward zero
    if places > 400:
        return x
    if places < -400:
        return 0.0 * x
    quantum = decimal.Decimal(1).scaleb(-places)
    result = decimal.Decimal(repr(x)).quantize(quantum, context=_CONTEXT)
    return float(result)


ARITY = {'SUM': (1, None), 'AVERAGE': (1, None), 'MIN': (1, None), 'MAX': (1, None), 'COUNT': (1, None),
         'AND': (1, None), 'OR': (1, None), 'CONCAT': (1, None), 'IF': (2, 3), 'NOT': (1, 1), 'ROUND': (2, 2),
         'LEN': (1, 1)}


class Evaluator:
    def __init__(self, lookup):
        self.lookup = lookup

    def eval(self, node: Node):
        kind = node.kind
        if kind == 'num' or kind == 'str' or kind == 'bool':
            return node.value
        if kind == 'ref':
            return self.lookup(node.value.row, node.value.col)
        if kind == 'range':
            return VALUE
        if kind == 'referr':
            return REF
        if kind == 'name':
            return NAME
        if kind == 'paren':
            return self.eval(node.children[0])
        if kind == 'unary':
            value = to_number(self.eval(node.children[0]))
            if isinstance(value, CellError):
                return value
            return -value if node.value == '-' else value
        if kind == 'binary':
            return self.binary(node)
        return self.call(node)

    def binary(self, node: Node):
        op = node.value
        a = self.eval(node.children[0])
        b = self.eval(node.children[1])
        if isinstance(a, CellError):
            return a
        if isinstance(b, CellError):
            return b
        if op == '&':
            return to_text(a) + to_text(b)
        if op in ('=', '<>', '<', '<=', '>', '>='):
            return compare(op, a, b)
        x, y = to_number(a), to_number(b)
        if isinstance(x, CellError):
            return x
        if isinstance(y, CellError):
            return y
        if op == '+':
            return finite(x + y)
        if op == '-':
            return finite(x - y)
        if op == '*':
            return finite(x * y)
        if op == '/':
            if y == 0:
                return DIV0
            return finite(x / y)
        if x == 0 and y < 0:
            return DIV0
        if x < 0 and y != int(y):
            return VALUE
        try:
            return finite(float(x ** y))
        except OverflowError:
            return VALUE

    # functions -------------------------------------------------------------------
    def argument_values(self, args):
        """(value, from_reference) pairs: ranges and plain references expand to their cells."""
        for arg in args:
            if arg.kind == 'range':
                for row, col in range_cells(arg):
                    yield self.lookup(row, col), True
            elif arg.kind == 'ref':
                yield self.lookup(arg.value.row, arg.value.col), True
            else:
                yield self.eval(arg), False

    def numbers(self, args):
        """List of floats, or a CellError."""
        result = []
        for value, from_reference in self.argument_values(args):
            if isinstance(value, CellError):
                return value
            kind = type(value)
            if kind is float:
                result.append(value)
            elif from_reference or value is EMPTY:
                continue
            elif kind is bool:
                result.append(1.0 if value else 0.0)
            else:
                return VALUE
        return result

    def call(self, node: Node):
        name, args = node.value, node.children
        if name not in ARITY:
            return NAME
        low, high = ARITY[name]
        if len(args) < low or (high is not None and len(args) > high):
            return VALUE
        if name in ('SUM', 'AVERAGE', 'MIN', 'MAX'):
            values = self.numbers(args)
            if isinstance(values, CellError):
                return values
            if name == 'SUM':
                total = 0.0
                for value in values:
                    total += value
                return finite(total)
            if name == 'AVERAGE':
                if not values:
                    return DIV0
                total = 0.0
                for value in values:
                    total += value
                return finite(total / len(values))
            if not values:
                return 0.0
            return min(values) if name == 'MIN' else max(values)
        if name == 'COUNT':
            return float(sum(1 for value, _ in self.argument_values(args) if type(value) is float))
        if name in ('AND', 'OR'):
            flags = []
            for value, from_reference in self.argument_values(args):
                if isinstance(value, CellError):
                    return value
                kind = type(value)
                if kind is bool:
                    flags.append(value)
                elif kind is float:
                    flags.append(value != 0)
                elif from_reference or value is EMPTY:
                    continue
                else:
                    return VALUE
            if not flags:
                return VALUE
            return all(flags) if name == 'AND' else any(flags)
        if name == 'CONCAT':
            parts = []
            for value, _ in self.argument_values(args):
                if isinstance(value, CellError):
                    return value
                parts.append(to_text(value))
            return ''.join(parts)
        if name == 'IF':
            condition = to_bool(self.eval(args[0]))
            if isinstance(condition, CellError):
                return condition
            if condition:
                return self.eval(args[1])
            return self.eval(args[2]) if len(args) == 3 else False
        if name == 'NOT':
            flag = to_bool(self.eval(args[0]))
            return flag if isinstance(flag, CellError) else not flag
        if name == 'ROUND':
            x = to_number(self.eval(args[0]))
            digits = to_number(self.eval(args[1]))
            if isinstance(x, CellError):
                return x
            if isinstance(digits, CellError):
                return digits
            return finite(round_half_away(x, digits))
        value = self.eval(args[0])
        if isinstance(value, CellError):
            return value
        return float(len(to_text(value)))
