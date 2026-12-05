"""Formula parser (draft). Supports numbers, plain references like A1, + - * /, parentheses and SUM(A1:B2).

Missing: strings, booleans, absolute references, comparisons, &, ^, unary operators, most functions, ...
"""
from __future__ import annotations

import re

from .refs import parse_address

TOKEN = re.compile(r'\s*(?:(\d+(?:\.\d+)?)|([A-Za-z]+\d+:[A-Za-z]+\d+)|([A-Za-z]+\d+)|([A-Za-z]+)|(.))')


class FormulaSyntaxError(Exception):
    pass


def tokenize(text):
    tokens = []
    pos = 0
    text = text.rstrip()
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            raise FormulaSyntaxError(text[pos:])
        number, cell_range, ref, name, op = m.groups()
        if number:
            tokens.append(('num', float(number)))
        elif cell_range:
            a, b = cell_range.split(':')
            tokens.append(('range', (parse_address(a), parse_address(b))))
        elif ref:
            tokens.append(('ref', parse_address(ref)))
        elif name:
            tokens.append(('name', name.upper()))
        else:
            tokens.append(('op', op))
        pos = m.end()
    tokens.append(('end', None))
    return tokens


class Parser:
    def __init__(self, text):
        self.tokens = tokenize(text)
        self.pos = 0

    def peek(self):
        return self.tokens[self.pos]

    def take(self):
        self.pos += 1
        return self.tokens[self.pos - 1]

    def parse(self):
        node = self.additive()
        if self.peek()[0] != 'end':
            raise FormulaSyntaxError('trailing input')
        return node

    def additive(self):
        node = self.term()
        while self.peek() in (('op', '+'), ('op', '-')):
            op = self.take()[1]
            node = ('bin', op, node, self.term())
        return node

    def term(self):
        node = self.atom()
        while self.peek() in (('op', '*'), ('op', '/')):
            op = self.take()[1]
            node = ('bin', op, node, self.atom())
        return node

    def atom(self):
        kind, value = self.take()
        if kind in ('num', 'ref', 'range'):
            return (kind, value)
        if kind == 'name' and self.peek() == ('op', '('):
            self.take()
            args = [self.additive()]
            while self.peek() == ('op', ','):
                self.take()
                args.append(self.additive())
            if self.take() != ('op', ')'):
                raise FormulaSyntaxError('expected )')
            return ('call', value, args)
        if (kind, value) == ('op', '('):
            node = self.additive()
            if self.take() != ('op', ')'):
                raise FormulaSyntaxError('expected )')
            return node
        raise FormulaSyntaxError('unexpected token')


def parse(text):
    return Parser(text).parse()
