"""Parser for the minisql dialect.

Status: CREATE TABLE (without constraints), INSERT (no column list) and a SELECT with one table, WHERE and
ORDER BY. Expressions only know literals, columns, comparisons, AND/OR and + - * /.
TODO: everything else in the specification (joins, grouping, subqueries, UPDATE/DELETE, ...).
"""
from __future__ import annotations

from . import nodes as n
from .errors import SQLError
from .tokenizer import tokenize


class Parser:
    def __init__(self, text):
        self.tokens = tokenize(text)
        self.pos = 0

    @property
    def tok(self):
        return self.tokens[self.pos]

    def advance(self):
        token = self.tokens[self.pos]
        if token.kind != 'EOF':
            self.pos += 1
        return token

    def error(self):
        return SQLError(f'syntax error near {self.tok.value!r}')

    def accept_kw(self, word):
        if self.tok.is_kw(word):
            self.advance()
            return True
        return False

    def accept_op(self, op):
        if self.tok.is_op(op):
            self.advance()
            return True
        return False

    def expect_kw(self, word):
        if not self.accept_kw(word):
            raise self.error()

    def expect_op(self, op):
        if not self.accept_op(op):
            raise self.error()

    def ident(self):
        if self.tok.kind != 'ID':
            raise self.error()
        return self.advance().value

    def statement(self):
        if self.tok.is_kw('SELECT'):
            stmt = self.select()
        elif self.tok.is_kw('CREATE'):
            stmt = self.create()
        elif self.tok.is_kw('INSERT'):
            stmt = self.insert()
        else:
            raise self.error()
        self.accept_op(';')
        if self.tok.kind != 'EOF':
            raise self.error()
        return stmt

    def create(self):
        self.expect_kw('CREATE')
        self.expect_kw('TABLE')
        name = self.ident()
        self.expect_op('(')
        columns = []
        while True:
            column = self.ident()
            columns.append(n.ColumnDef(column, self.ident().upper()))
            if self.accept_op(')'):
                return n.CreateTable(name, columns)
            self.expect_op(',')

    def insert(self):
        self.expect_kw('INSERT')
        self.expect_kw('INTO')
        table = self.ident()
        self.expect_kw('VALUES')
        rows = []
        while True:
            self.expect_op('(')
            row = [self.expr()]
            while self.accept_op(','):
                row.append(self.expr())
            self.expect_op(')')
            rows.append(row)
            if not self.accept_op(','):
                return n.Insert(table, rows)

    def select(self):
        self.expect_kw('SELECT')
        items = []
        while True:
            if self.accept_op('*'):
                items.append(n.SelectItem(None))
            else:
                expr = self.expr()
                alias = self.ident() if self.accept_kw('AS') else None
                items.append(n.SelectItem(expr, alias))
            if not self.accept_op(','):
                break
        stmt = n.Select(items)
        if self.accept_kw('FROM'):
            stmt.table = self.ident()
        if self.accept_kw('WHERE'):
            stmt.where = self.expr()
        if self.accept_kw('ORDER'):
            self.expect_kw('BY')
            while True:
                expr = self.expr()
                descending = self.accept_kw('DESC')
                if not descending:
                    self.accept_kw('ASC')
                stmt.order_by.append((expr, descending))
                if not self.accept_op(','):
                    break
        return stmt

    # expressions: OR > AND > comparison > additive > multiplicative > primary
    def expr(self):
        left = self.and_expr()
        while self.accept_kw('OR'):
            left = n.Binary('OR', left, self.and_expr())
        return left

    def and_expr(self):
        left = self.comparison()
        while self.accept_kw('AND'):
            left = n.Binary('AND', left, self.comparison())
        return left

    def comparison(self):
        left = self.additive()
        while self.tok.is_op('=', '!=', '<>', '<', '<=', '>', '>='):
            op = self.advance().value
            left = n.Binary('!=' if op == '<>' else op, left, self.additive())
        return left

    def additive(self):
        left = self.multiplicative()
        while self.tok.is_op('+', '-'):
            op = self.advance().value
            left = n.Binary(op, left, self.multiplicative())
        return left

    def multiplicative(self):
        left = self.primary()
        while self.tok.is_op('*', '/'):
            op = self.advance().value
            left = n.Binary(op, left, self.primary())
        return left

    def primary(self):
        tok = self.tok
        if tok.kind in ('INT', 'REAL', 'STR'):
            self.advance()
            return n.Literal(tok.value)
        if tok.is_kw('NULL'):
            self.advance()
            return n.Literal(None)
        if tok.is_op('-'):
            self.advance()
            inner = self.primary()
            return n.Binary('-', n.Literal(0), inner)
        if self.accept_op('('):
            inner = self.expr()
            self.expect_op(')')
            return inner
        if tok.kind == 'ID':
            self.advance()
            return n.Column(None, tok.value)
        raise self.error()


def parse(text):
    return Parser(text).statement()
