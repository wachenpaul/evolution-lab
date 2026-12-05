"""Recursive-descent parser: SQL text -> statement node."""
from __future__ import annotations

from . import nodes as n
from .errors import SQLError
from .tokenizer import Token, tokenize

TYPES = ('INTEGER', 'REAL', 'TEXT')


class Parser:
    def __init__(self, text: str):
        self.tokens = tokenize(text)
        self.pos = 0

    # helpers -------------------------------------------------------------
    @property
    def tok(self) -> Token:
        return self.tokens[self.pos]

    def peek(self, offset: int = 1) -> Token:
        return self.tokens[min(self.pos + offset, len(self.tokens) - 1)]

    def advance(self) -> Token:
        token = self.tokens[self.pos]
        if token.kind != 'EOF':
            self.pos += 1
        return token

    def error(self, token: Token | None = None):
        token = token or self.tok
        if token.kind == 'EOF':
            return SQLError('syntax error: incomplete input')
        return SQLError(f'syntax error near {token.value!r} at position {token.pos}')

    def accept_kw(self, *words) -> bool:
        if self.tok.is_kw(*words):
            self.advance()
            return True
        return False

    def accept_op(self, *ops) -> bool:
        if self.tok.is_op(*ops):
            self.advance()
            return True
        return False

    def expect_kw(self, word: str) -> None:
        if not self.accept_kw(word):
            raise self.error()

    def expect_op(self, op: str) -> None:
        if not self.accept_op(op):
            raise self.error()

    def ident(self) -> str:
        if self.tok.kind != 'ID':
            raise self.error()
        return self.advance().value

    # statements ----------------------------------------------------------
    def statement(self):
        if self.tok.is_kw('SELECT'):
            stmt = self.select()
        elif self.tok.is_kw('CREATE'):
            stmt = self.create()
        elif self.tok.is_kw('DROP'):
            self.advance()
            self.expect_kw('TABLE')
            stmt = n.DropTable(self.ident())
        elif self.tok.is_kw('INSERT'):
            stmt = self.insert()
        elif self.tok.is_kw('UPDATE'):
            stmt = self.update()
        elif self.tok.is_kw('DELETE'):
            stmt = self.delete()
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
            column = n.ColumnDef(self.ident(), '')
            if self.tok.kind != 'ID' or self.tok.value.upper() not in TYPES:
                raise self.error()
            column.type = self.advance().value.upper()
            while True:
                if self.accept_kw('NOT'):
                    self.expect_kw('NULL')
                    column.not_null = True
                elif self.accept_kw('PRIMARY'):
                    self.expect_kw('KEY')
                    column.primary_key = True
                elif self.accept_kw('UNIQUE'):
                    column.unique = True
                else:
                    break
            columns.append(column)
            if self.accept_op(')'):
                break
            self.expect_op(',')
        return n.CreateTable(name, columns)

    def insert(self):
        self.expect_kw('INSERT')
        self.expect_kw('INTO')
        table = self.ident()
        columns = None
        if self.accept_op('('):
            columns = [self.ident()]
            while self.accept_op(','):
                columns.append(self.ident())
            self.expect_op(')')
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
                break
        return n.Insert(table, columns, rows)

    def update(self):
        self.expect_kw('UPDATE')
        table = self.ident()
        self.expect_kw('SET')
        assignments = []
        while True:
            column = self.ident()
            self.expect_op('=')
            assignments.append((column, self.expr()))
            if not self.accept_op(','):
                break
        where = self.expr() if self.accept_kw('WHERE') else None
        return n.Update(table, assignments, where)

    def delete(self):
        self.expect_kw('DELETE')
        self.expect_kw('FROM')
        table = self.ident()
        where = self.expr() if self.accept_kw('WHERE') else None
        return n.Delete(table, where)

    def select(self) -> n.Select:
        self.expect_kw('SELECT')
        stmt = n.Select(items=[])
        if self.accept_kw('DISTINCT'):
            stmt.distinct = True
        else:
            self.accept_kw('ALL')
        while True:
            stmt.items.append(self.select_item())
            if not self.accept_op(','):
                break
        if self.accept_kw('FROM'):
            stmt.source = self.from_clause()
        if self.accept_kw('WHERE'):
            stmt.where = self.expr()
        if self.accept_kw('GROUP'):
            self.expect_kw('BY')
            stmt.group_by = [self.expr()]
            while self.accept_op(','):
                stmt.group_by.append(self.expr())
        if self.accept_kw('HAVING'):
            stmt.having = self.expr()
        if self.accept_kw('ORDER'):
            self.expect_kw('BY')
            while True:
                expr = self.expr()
                descending = False
                if self.accept_kw('DESC'):
                    descending = True
                else:
                    self.accept_kw('ASC')
                stmt.order_by.append(n.OrderTerm(expr, descending))
                if not self.accept_op(','):
                    break
        if self.accept_kw('LIMIT'):
            stmt.limit = self.count()
            if self.accept_kw('OFFSET'):
                stmt.offset = self.count()
        return stmt

    def count(self) -> int:
        if self.tok.kind != 'INT':
            raise self.error()
        return self.advance().value

    def select_item(self) -> n.SelectItem:
        if self.accept_op('*'):
            return n.SelectItem(None, star=True)
        if self.tok.kind == 'ID' and self.peek().is_op('.') and self.peek(2).is_op('*'):
            table = self.advance().value
            self.advance()
            self.advance()
            return n.SelectItem(None, star=True, star_table=table)
        expr = self.expr()
        alias = None
        if self.accept_kw('AS'):
            alias = self.ident()
        elif self.tok.kind == 'ID':
            alias = self.advance().value
        return n.SelectItem(expr, alias)

    def from_clause(self):
        source = self.from_item()
        while True:
            if self.accept_op(','):
                source = n.Join(source, self.from_item(), 'CROSS', None)
                continue
            if self.tok.is_kw('LEFT'):
                self.advance()
                self.accept_kw('OUTER')
                self.expect_kw('JOIN')
                kind = 'LEFT'
            elif self.tok.is_kw('INNER', 'CROSS'):
                kind = 'CROSS' if self.advance().value == 'CROSS' else 'INNER'
                self.expect_kw('JOIN')
            elif self.accept_kw('JOIN'):
                kind = 'INNER'
            else:
                return source
            right = self.from_item()
            on = self.expr() if self.accept_kw('ON') else None
            source = n.Join(source, right, kind, on)

    def from_item(self):
        if self.accept_op('('):
            if not self.tok.is_kw('SELECT'):
                raise self.error()
            select = self.select()
            self.expect_op(')')
            self.accept_kw('AS')
            return n.SubqueryRef(select, self.ident())
        name = self.ident()
        alias = None
        if self.accept_kw('AS'):
            alias = self.ident()
        elif self.tok.kind == 'ID':
            alias = self.advance().value
        return n.TableRef(name, alias)

    # expressions -----------------------------------------------------------
    def expr(self):
        return self.or_expr()

    def or_expr(self):
        left = self.and_expr()
        while self.accept_kw('OR'):
            left = n.Binary('OR', left, self.and_expr())
        return left

    def and_expr(self):
        left = self.not_expr()
        while self.accept_kw('AND'):
            left = n.Binary('AND', left, self.not_expr())
        return left

    def not_expr(self):
        if self.accept_kw('NOT'):
            return n.Unary('NOT', self.not_expr())
        return self.equality()

    def equality(self):
        left = self.comparison()
        while True:
            tok = self.tok
            if tok.is_op('=', '==', '!=', '<>'):
                self.advance()
                op = {'==': '=', '<>': '!='}.get(tok.value, tok.value)
                left = n.Binary(op, left, self.comparison())
            elif tok.is_kw('IS'):
                self.advance()
                negated = self.accept_kw('NOT')
                self.expect_kw('NULL')
                left = n.IsNull(left, negated)
            elif tok.is_kw('NOT') and self.peek().is_kw('IN', 'LIKE', 'BETWEEN'):
                self.advance()
                left = self.postfix(left, True)
            elif tok.is_kw('IN', 'LIKE', 'BETWEEN'):
                left = self.postfix(left, False)
            else:
                return left

    def postfix(self, left, negated):
        word = self.advance().value
        if word == 'LIKE':
            return n.Like(left, self.comparison(), negated)
        if word == 'BETWEEN':
            low = self.comparison()
            self.expect_kw('AND')
            return n.Between(left, low, self.comparison(), negated)
        self.expect_op('(')
        if self.tok.is_kw('SELECT'):
            select = self.select()
            self.expect_op(')')
            return n.InSelect(left, select, negated)
        items = [self.expr()]
        while self.accept_op(','):
            items.append(self.expr())
        self.expect_op(')')
        return n.InList(left, items, negated)

    def comparison(self):
        left = self.additive()
        while self.tok.is_op('<', '<=', '>', '>='):
            op = self.advance().value
            left = n.Binary(op, left, self.additive())
        return left

    def additive(self):
        left = self.multiplicative()
        while self.tok.is_op('+', '-'):
            op = self.advance().value
            left = n.Binary(op, left, self.multiplicative())
        return left

    def multiplicative(self):
        left = self.concat()
        while self.tok.is_op('*', '/', '%'):
            op = self.advance().value
            left = n.Binary(op, left, self.concat())
        return left

    def concat(self):
        left = self.unary()
        while self.accept_op('||'):
            left = n.Binary('||', left, self.unary())
        return left

    def unary(self):
        if self.tok.is_op('-', '+'):
            op = self.advance().value
            return n.Unary(op, self.unary())
        return self.primary()

    def primary(self):
        tok = self.tok
        if tok.kind in ('INT', 'REAL', 'STR'):
            self.advance()
            return n.Literal(tok.value)
        if tok.is_kw('NULL'):
            self.advance()
            return n.Literal(None)
        if tok.is_op('('):
            self.advance()
            if self.tok.is_kw('SELECT'):
                select = self.select()
                self.expect_op(')')
                return n.ScalarSubquery(select)
            inner = self.expr()
            self.expect_op(')')
            return inner
        if tok.is_kw('EXISTS'):
            self.advance()
            self.expect_op('(')
            select = self.select()
            self.expect_op(')')
            return n.Exists(select)
        if tok.is_kw('CASE'):
            return self.case()
        if tok.kind == 'ID':
            self.advance()
            if self.accept_op('('):
                return self.call(tok.value)
            if self.accept_op('.'):
                return n.Column(tok.value, self.ident())
            return n.Column(None, tok.value)
        raise self.error()

    def call(self, name):
        if self.accept_op('*'):
            self.expect_op(')')
            return n.Func(name, [], star=True)
        if self.accept_op(')'):
            return n.Func(name, [])
        distinct = self.accept_kw('DISTINCT')
        args = [self.expr()]
        while self.accept_op(','):
            args.append(self.expr())
        self.expect_op(')')
        return n.Func(name, args, distinct=distinct)

    def case(self):
        self.expect_kw('CASE')
        operand = None if self.tok.is_kw('WHEN') else self.expr()
        whens = []
        while self.accept_kw('WHEN'):
            condition = self.expr()
            self.expect_kw('THEN')
            whens.append((condition, self.expr()))
        if not whens:
            raise self.error()
        default = self.expr() if self.accept_kw('ELSE') else None
        self.expect_kw('END')
        return n.Case(operand, whens, default)


def parse(text: str):
    return Parser(text).statement()
