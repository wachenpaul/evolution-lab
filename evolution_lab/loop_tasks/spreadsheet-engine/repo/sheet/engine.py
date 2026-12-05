"""The Sheet (draft): stores inputs and evaluates formulas recursively whenever a value is read."""
from __future__ import annotations

from .formula import FormulaSyntaxError, parse
from .refs import parse_address
from .values import DIV0, NAME, VALUE, CellError, to_text


class Sheet:
    def __init__(self):
        self._inputs = {}

    def set(self, addr, text):
        pos = parse_address(addr)
        if text == '':
            self._inputs.pop(pos, None)
        else:
            self._inputs[pos] = text

    def get_input(self, addr):
        return self._inputs.get(parse_address(addr), '')

    def value(self, addr):
        return self._value(parse_address(addr))

    def display(self, addr):
        return to_text(self.value(addr))

    def copy(self, source, target):
        raise NotImplementedError

    def insert_rows(self, row, count=1):
        raise NotImplementedError

    def delete_rows(self, row, count=1):
        raise NotImplementedError

    def insert_cols(self, col, count=1):
        raise NotImplementedError

    def delete_cols(self, col, count=1):
        raise NotImplementedError

    def to_csv(self):
        if not self._inputs:
            return ''
        rows = max(r for r, _ in self._inputs)
        cols = max(c for _, c in self._inputs)
        return ''.join(','.join(to_text(self._value((r, c))) for c in range(1, cols + 1)) + '\n'
                       for r in range(1, rows + 1))

    # evaluation (no cycle detection yet) -------------------------------------------------------
    def _value(self, pos):
        text = self._inputs.get(pos)
        if text is None:
            return None
        if text.startswith('='):
            try:
                node = parse(text[1:])
            except (FormulaSyntaxError, ValueError):
                return NAME
            return self._eval(node)
        try:
            return float(text)
        except ValueError:
            return text

    def _eval(self, node):
        kind = node[0]
        if kind == 'num':
            return node[1]
        if kind == 'ref':
            value = self._value(node[1])
            return 0.0 if value is None else value
        if kind == 'range':
            return VALUE
        if kind == 'bin':
            a, b = self._eval(node[2]), self._eval(node[3])
            for v in (a, b):
                if isinstance(v, CellError):
                    return v
                if not isinstance(v, float):
                    return VALUE
            op = node[1]
            if op == '+':
                return a + b
            if op == '-':
                return a - b
            if op == '*':
                return a * b
            if b == 0:
                return DIV0
            return a / b
        if kind == 'call' and node[1] == 'SUM':
            total = 0.0
            for arg in node[2]:
                if arg[0] == 'range':
                    (r1, c1), (r2, c2) = arg[1]
                    for r in range(r1, r2 + 1):
                        for c in range(c1, c2 + 1):
                            v = self._value((r, c))
                            if isinstance(v, float):
                                total += v
                else:
                    v = self._eval(arg)
                    if isinstance(v, CellError):
                        return v
                    total += v
            return total
        return NAME
