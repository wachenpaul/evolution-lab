"""Recursive-descent parser for Pebble."""
from __future__ import annotations

from . import nodes as n
from .errors import PebbleError
from .lexer import Token, tokenize

COMPARISONS = ('==', '!=', '<', '<=', '>', '>=')


class Parser:
    def __init__(self, source: str):
        self.tokens = tokenize(source)
        self.pos = 0
        self.loop_depth = 0
        self.function_depth = 0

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
        start = self.tok.line
        node = self.statement_body()
        node.start_line = start
        return node

    def statement_body(self):
        tok = self.tok
        if tok.is_kw('let'):
            self.advance()
            name = self.expect_ident()
            self.expect_op('=')
            value = self.expr()
            self.expect_op(';')
            return n.Let(name.value, value, name.line)
        if tok.is_kw('fn') and self.peek().kind == 'IDENT':
            self.advance()
            name = self.advance()
            function = self.function_rest(name.value)
            return n.FnDecl(name.value, function, name.line)
        if tok.is_kw('if'):
            branches = []
            self.advance()
            branches.append((self.expr(), self.block(), tok.line))
            otherwise = None
            while True:
                if self.tok.is_kw('elif'):
                    line = self.advance().line
                    branches.append((self.expr(), self.block(), line))
                elif self.tok.is_kw('else'):
                    self.advance()
                    otherwise = self.block()
                    break
                else:
                    break
            return n.If(branches, otherwise)
        if tok.is_kw('while'):
            self.advance()
            condition = self.expr()
            return n.While(condition, self.loop_body(), tok.line)
        if tok.is_kw('for'):
            self.advance()
            name = self.expect_ident()
            if not self.tok.is_kw('in'):
                raise self.unexpected()
            self.advance()
            iterable = self.expr()
            return n.For(name.value, iterable, self.loop_body(), tok.line)
        if tok.is_kw('return'):
            if self.function_depth == 0:
                raise self.fail('return outside function')
            self.advance()
            value = None if self.tok.is_op(';') else self.expr()
            self.expect_op(';')
            return n.Return(value)
        if tok.is_kw('break', 'continue'):
            if self.loop_depth == 0:
                raise self.fail(f'{tok.value} outside loop')
            self.advance()
            self.expect_op(';')
            return n.Break() if tok.value == 'break' else n.Continue()
        if tok.is_op('{'):
            return self.block()
        expr = self.expr()
        if self.tok.is_op('='):
            equals = self.advance()
            value = self.expr()
            self.expect_op(';')
            if isinstance(expr, n.Name):
                return n.Assign(expr.name, value, expr.line)
            if isinstance(expr, n.Index):
                return n.IndexAssign(expr.target, expr.index, value, expr.line)
            raise self.fail('invalid assignment target', equals)
        self.expect_op(';')
        return n.ExprStmt(expr)

    def loop_body(self) -> n.Block:
        self.loop_depth += 1
        try:
            return self.block()
        finally:
            self.loop_depth -= 1

    def function_rest(self, name) -> n.FnExpr:
        self.expect_op('(')
        params = []
        if not self.tok.is_op(')'):
            while True:
                param = self.expect_ident()
                if param.value in params:
                    raise self.fail(f'duplicate parameter {param.value}', param)
                params.append(param.value)
                if self.tok.is_op(','):
                    self.advance()
                    continue
                break
        self.expect_op(')')
        saved = self.loop_depth
        self.loop_depth = 0
        self.function_depth += 1
        try:
            body = self.block()
        finally:
            self.loop_depth = saved
            self.function_depth -= 1
        return n.FnExpr(params, body, name)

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
                low = None if self.tok.is_op(':') else self.expr()
                if self.tok.is_op(':'):
                    self.advance()
                    high = None if self.tok.is_op(']') else self.expr()
                    self.expect_op(']')
                    expr = n.Slice(expr, low, high, tok.line)
                else:
                    self.expect_op(']')
                    expr = n.Index(expr, low, tok.line)
            elif tok.is_op('.'):
                self.advance()
                name = self.expect_ident()
                self.expect_op('(')
                expr = n.MethodCall(expr, name.value, self.arguments(), name.line)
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
        if tok.is_op('{'):
            self.advance()
            pairs = []
            while not self.tok.is_op('}'):
                key = self.expr()
                colon = self.expect_op(':')
                pairs.append((key, self.expr(), colon.line))
                if self.tok.is_op(','):
                    self.advance()
                elif not self.tok.is_op('}'):
                    raise self.unexpected()
            self.advance()
            return n.MapLit(pairs)
        if tok.is_kw('fn'):
            self.advance()
            return self.function_rest(None)
        raise self.unexpected()


def parse(source: str) -> n.Block:
    return Parser(source).program()
