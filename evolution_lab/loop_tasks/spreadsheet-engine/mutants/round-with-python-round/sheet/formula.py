"""Formula tokenizer and parser. ``parse(text)`` takes the text after '='."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .refs import MAX_COL, MAX_ROW, col_to_index


class FormulaSyntaxError(Exception):
    pass


@dataclass(frozen=True)
class Tok:
    kind: str       # NUM STR BOOL REF RANGE REFERR NAME OP EOF
    value: object
    start: int
    end: int


@dataclass(frozen=True)
class RefPart:
    row: int
    col: int
    abs_row: bool
    abs_col: bool


def _digit(ch: str) -> bool:
    return '0' <= ch <= '9'


OPERATORS = ('<>', '<=', '>=', '+', '-', '*', '/', '^', '&', '=', '<', '>', '(', ')', ',')


def _ref_at(text: str, i: int):
    """Match a reference at i: returns (RefPart, end) or None."""
    j = i
    abs_col = j < len(text) and text[j] == '$'
    if abs_col:
        j += 1
    k = j
    while k < len(text) and text[k].isascii() and text[k].isalpha():
        k += 1
    letters = text[j:k]
    if not 1 <= len(letters) <= 2:
        return None
    m = k
    abs_row = m < len(text) and text[m] == '$'
    if abs_row:
        m += 1
    d = m
    while d < len(text) and _digit(text[d]):
        d += 1
    digits = text[m:d]
    if not digits or digits[0] == '0':
        return None
    if d < len(text) and (text[d].isascii() and text[d].isalnum() or text[d] in '_($.'):
        return None
    row, col = int(digits), col_to_index(letters)
    if row > MAX_ROW or col > MAX_COL:
        return None
    return RefPart(row, col, abs_row, abs_col), d


def tokenize(text: str) -> list[Tok]:
    tokens = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in ' \t':
            i += 1
            continue
        start = i
        if _digit(ch) or (ch == '.' and i + 1 < n and _digit(text[i + 1])):
            j = i
            while j < n and _digit(text[j]):
                j += 1
            if j < n and text[j] == '.':
                j += 1
                if not (j < n and _digit(text[j])):
                    raise FormulaSyntaxError('bad number')
                while j < n and _digit(text[j]):
                    j += 1
            if j < n and text[j] in 'eE':
                k = j + 1
                if k < n and text[k] in '+-':
                    k += 1
                if not (k < n and _digit(text[k])):
                    raise FormulaSyntaxError('bad exponent')
                while k < n and _digit(text[k]):
                    k += 1
                j = k
            if text[start] == '.':
                raise FormulaSyntaxError('bad number')
            tokens.append(Tok('NUM', float(text[start:j]), start, j))
            i = j
            continue
        if ch == '"':
            j = i + 1
            parts = []
            while True:
                if j >= n:
                    raise FormulaSyntaxError('unterminated string')
                if text[j] == '"':
                    if j + 1 < n and text[j + 1] == '"':
                        parts.append('"')
                        j += 2
                        continue
                    j += 1
                    break
                parts.append(text[j])
                j += 1
            tokens.append(Tok('STR', ''.join(parts), start, j))
            i = j
            continue
        if text.startswith('#REF!', i):
            tokens.append(Tok('REFERR', None, start, i + 5))
            i += 5
            continue
        if ch == '$' or (ch.isascii() and ch.isalpha()):
            match = _ref_at(text, i)
            if match is not None:
                first, end = match
                if end < n and text[end] == ':':
                    second = _ref_at(text, end + 1)
                    if second is None:
                        raise FormulaSyntaxError('bad range')
                    tokens.append(Tok('RANGE', (first, second[0]), start, second[1]))
                    i = second[1]
                else:
                    tokens.append(Tok('REF', first, start, end))
                    i = end
                continue
            if ch == '$':
                raise FormulaSyntaxError('bad reference')
            j = i
            while j < n and (text[j].isascii() and text[j].isalnum() or text[j] in '_.'):
                j += 1
            word = text[i:j]
            after = j
            while after < n and text[after] in ' \t':
                after += 1
            if word.upper() in ('TRUE', 'FALSE') and not (after < n and text[after] == '('):
                tokens.append(Tok('BOOL', word.upper() == 'TRUE', start, j))
            else:
                tokens.append(Tok('NAME', word, start, j))
            i = j
            continue
        for op in OPERATORS:
            if text.startswith(op, i):
                tokens.append(Tok('OP', op, start, i + len(op)))
                i += len(op)
                break
        else:
            raise FormulaSyntaxError(f'unexpected {ch!r}')
    tokens.append(Tok('EOF', None, n, n))
    return tokens


# syntax tree ----------------------------------------------------------------------

@dataclass(eq=False)
class Node:
    kind: str                  # num str bool ref range referr name call unary binary paren
    value: object = None
    children: list = field(default_factory=list)
    token: Optional[Tok] = None


class Parser:
    def __init__(self, text: str):
        self.tokens = tokenize(text)
        self.pos = 0

    @property
    def tok(self) -> Tok:
        return self.tokens[self.pos]

    def take(self) -> Tok:
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def is_op(self, *ops) -> bool:
        return self.tok.kind == 'OP' and self.tok.value in ops

    def parse(self) -> Node:
        node = self.comparison()
        if self.tok.kind != 'EOF':
            raise FormulaSyntaxError('trailing input')
        return node

    def comparison(self):
        node = self.concat()
        while self.is_op('=', '<>', '<', '<=', '>', '>='):
            op = self.take().value
            node = Node('binary', op, [node, self.concat()])
        return node

    def concat(self):
        node = self.additive()
        while self.is_op('&'):
            self.take()
            node = Node('binary', '&', [node, self.additive()])
        return node

    def additive(self):
        node = self.term()
        while self.is_op('+', '-'):
            op = self.take().value
            node = Node('binary', op, [node, self.term()])
        return node

    def term(self):
        node = self.power()
        while self.is_op('*', '/'):
            op = self.take().value
            node = Node('binary', op, [node, self.power()])
        return node

    def power(self):
        base = self.unary()
        if self.is_op('^'):
            self.take()
            return Node('binary', '^', [base, self.power()])
        return base

    def unary(self):
        if self.is_op('+', '-'):
            op = self.take().value
            return Node('unary', op, [self.unary()])
        return self.primary()

    def primary(self):
        tok = self.take()
        if tok.kind == 'NUM':
            return Node('num', tok.value)
        if tok.kind == 'STR':
            return Node('str', tok.value)
        if tok.kind == 'BOOL':
            return Node('bool', tok.value)
        if tok.kind == 'REF':
            return Node('ref', tok.value, token=tok)
        if tok.kind == 'RANGE':
            return Node('range', tok.value, token=tok)
        if tok.kind == 'REFERR':
            return Node('referr', None, token=tok)
        if tok.kind == 'NAME':
            if self.is_op('('):
                self.take()
                args = []
                if not self.is_op(')'):
                    while True:
                        args.append(self.comparison())
                        if self.is_op(','):
                            self.take()
                            continue
                        break
                if not self.is_op(')'):
                    raise FormulaSyntaxError('expected )')
                self.take()
                return Node('call', tok.value.upper(), args)
            return Node('name', tok.value)
        if tok.kind == 'OP' and tok.value == '(':
            inner = self.comparison()
            if not self.is_op(')'):
                raise FormulaSyntaxError('expected )')
            self.take()
            return Node('paren', None, [inner])
        raise FormulaSyntaxError('unexpected token')


def parse(text: str) -> Node:
    return Parser(text).parse()


def references(node: Node, out: list) -> list:
    """All ref/range/referr nodes in source order."""
    if node.kind in ('ref', 'range', 'referr'):
        out.append(node)
    for child in node.children:
        references(child, out)
    return out
