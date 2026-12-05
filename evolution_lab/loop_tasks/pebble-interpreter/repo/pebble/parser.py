"""Recursive-descent parser for Pebble.

Status: expressions (without slices, method calls, map literals and function expressions), let, assignment,
if/else, while and blocks. See the TODO markers.
"""
from __future__ import annotations

from . import nodes as n
from .errors import PebbleError
from .lexer import Token, tokenize

COMPARISONS = ('==', '!=', '<', '<=', '>', '>=')


class Parser:
    def __init__(self, source: str):
        self.tokens = tokenize(source)
        self.pos = 0

    @property
    def tok(self) -> Token:
        return self.tokens[self.pos]

    def peek(self) -> Token:
        return self.tokens[min(self.pos + 1, len(self.tokens) - 1)]

    def advance(self) -> Token:
        token = self.tokens[self.pos]
        if token.kind != 'EOF':
            self.pos += 1
        return token

    def fail(self, message: str, token: Token | None = None):
        token = token or self.tok
        return PebbleError('SyntaxError', message, token.line)

    def unexpected(self):
        token = self.tok
        if token.kind == 'EOF':
            return self.fail('unexpected end of input')
        return self.fail(f'unexpected {token.value!r}')

    def expect_op(self, op: str) -> Token:
        if not self.tok.is_op(op):
            raise self.unexpected()
        return self.advance()

    def expect_ident(self) -> Token:
        if self.tok.kind != 'IDENT':
            raise self.unexpected()
        return self.advance()

    # statements -------------------------------------------------------------------
    def program(self) -> n.Block:
        body = []
        while self.tok.kind != 'EOF':
            body.append(self.statement())
        return n.Block(body)

    def block(self) -> n.Block:
        self.expect_op('{')
        body = []
        while not self.tok.is_op('}'):
            if self.tok.kind == 'EOF':
                raise self.unexpected()
            body.append(self.statement())
        self.advance()
        return n.Block(body)

    def statement(self):
        tok = self.tok
        if tok.is_kw('let'):
            self.advance()
            name = self.expect_ident()
            self.expect_op('=')
            value = self.expr()
            self.expect_op(';')
            return n.Let(name.value, value, name.line)
        if tok.is_kw('if'):
            self.advance()
            branches = [(self.expr(), self.block(), tok.line)]
            otherwise = None
            if self.tok.is_kw('else'):
                self.advance()
                otherwise = self.block()
            # TODO: elif
            return n.If(branches, otherwise)
        if tok.is_kw('while'):
            self.advance()
            condition = self.expr()
            return n.While(condition, self.block(), tok.line)
        # TODO: fn declarations, for, return, break, continue
        if tok.is_op('{'):
            return self.block()
        expr = self.expr()
        if self.tok.is_op('='):
            self.advance()
            value = self.expr()
            self.expect_op(';')
            if isinstance(expr, n.Name):
                return n.Assign(expr.name, value, expr.line)
            if isinstance(expr, n.Index):
                return n.IndexAssign(expr.target, expr.index, value, expr.line)
            raise self.fail('invalid assignment target')
        self.expect_op(';')
        return n.ExprStmt(expr)

    # expressions ----------------------------------------------------------------
    def expr(self):
        left = self.and_expr()
        while self.tok.is_kw('or'):
            line = self.advance().line
            left = n.Logical('or', left, self.and_expr(), line)
        return left

    def and_expr(self):
        left = self.not_expr()
        while self.tok.is_kw('and'):
            line = self.advance().line
            left = n.Logical('and', left, self.not_expr(), line)
        return left

    def not_expr(self):
        if self.tok.is_kw('not'):
            line = self.advance().line
            return n.Unary('not', self.not_expr(), line)
        return self.comparison()

    def comparison(self):
        left = self.additive()
        if self.tok.kind == 'OP' and self.tok.value in COMPARISONS:
            token = self.advance()
            left = n.Binary(token.value, left, self.additive(), token.line)
            if self.tok.kind == 'OP' and self.tok.value in COMPARISONS:
                raise self.fail('chained comparison')
        return left

    def additive(self):
        left = self.term()
        while self.tok.is_op('+', '-'):
            token = self.advance()
            left = n.Binary(token.value, left, self.term(), token.line)
        return left

    def term(self):
        left = self.unary()
        while self.tok.is_op('*', '/', '%'):
            token = self.advance()
            left = n.Binary(token.value, left, self.unary(), token.line)
        return left

    def unary(self):
        if self.tok.is_op('-'):
            line = self.advance().line
            return n.Unary('-', self.unary(), line)
        return self.postfix()

    def postfix(self):
        expr = self.primary()
        while True:
            tok = self.tok
            if tok.is_op('('):
                self.advance()
                expr = n.Call(expr, self.arguments(), tok.line)
            elif tok.is_op('['):
                self.advance()
                index = self.expr()
                self.expect_op(']')
                expr = n.Index(expr, index, tok.line)
            # TODO: slices a[i:j] and method calls x.name(...)
            else:
                return expr

    def arguments(self) -> list:
        args = []
        if self.tok.is_op(')'):
            self.advance()
            return args
        while True:
            args.append(self.expr())
            if self.tok.is_op(','):
                self.advance()
                continue
            self.expect_op(')')
            return args

    def primary(self):
        tok = self.tok
        if tok.kind in ('INT', 'STRING'):
            self.advance()
            return n.Const(tok.value)
        if tok.is_kw('true', 'false'):
            self.advance()
            return n.Const(tok.value == 'true')
        if tok.is_kw('nil'):
            self.advance()
            return n.Const(None)
        if tok.kind == 'IDENT':
            self.advance()
            return n.Name(tok.value, tok.line)
        if tok.is_op('('):
            self.advance()
            inner = self.expr()
            self.expect_op(')')
            return inner
        if tok.is_op('['):
            self.advance()
            items = []
            while not self.tok.is_op(']'):
                items.append(self.expr())
                if self.tok.is_op(','):
                    self.advance()
                elif not self.tok.is_op(']'):
                    raise self.unexpected()
            self.advance()
            return n.ListLit(items)
        # TODO: map literals and fn(...) {...} expressions
        raise self.unexpected()


def parse(source: str) -> n.Block:
    return Parser(source).program()
