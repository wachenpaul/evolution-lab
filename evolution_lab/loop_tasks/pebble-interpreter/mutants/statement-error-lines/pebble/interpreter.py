"""Evaluator: compiles the syntax tree into nested Python closures, then runs them.

Environments are ``Env`` objects (a dict of names and a parent). Statements return ``None`` to continue,
``BREAK`` / ``CONTINUE``, or a ``(RETURN, value)`` tuple.
"""
from __future__ import annotations

from . import nodes as n
from .errors import PebbleError
from .runtime import (BUILTINS, Builtin, Function, call_method, check_key, equal, key_repr, type_name,
                      wrong_arity)

MAX_DEPTH = 1000
BREAK = object()
CONTINUE = object()
RETURN = object()
MISSING = object()


class Env:
    __slots__ = ('vars', 'parent')

    def __init__(self, parent, values=None):
        self.vars = {} if values is None else values
        self.parent = parent


class State:
    def __init__(self, out):
        self.out = out
        self.depth = 0


def declares(block: n.Block) -> bool:
    return any(isinstance(stmt, (n.Let, n.FnDecl)) for stmt in block.body)


class Compiler:
    def __init__(self, state: State):
        self.state = state

    # statements ---------------------------------------------------------------------
    def block(self, block: n.Block, new_scope: bool):
        stmts = [self.stmt(stmt) for stmt in block.body]
        new_scope = new_scope and declares(block)
        if len(stmts) == 1 and not new_scope:
            return stmts[0]

        if new_scope:
            def run(env):
                env = Env(env)
                for stmt in stmts:
                    result = stmt(env)
                    if result is not None:
                        return result
                return None
        else:
            def run(env):
                for stmt in stmts:
                    result = stmt(env)
                    if result is not None:
                        return result
                return None
        return run

    def stmt(self, node):
        method = getattr(self, 'stmt_' + type(node).__name__)
        compiled = method(node)
        line = getattr(node, 'start_line', None)
        if line is None:
            return compiled

        def run(env):
            try:
                return compiled(env)
            except PebbleError as error:
                if getattr(error, 'located', False):
                    raise
                located = PebbleError(error.kind, error.message, line)
                located.located = True
                raise located from None
        return run

    def stmt_Block(self, node):
        return self.block(node, True)

    def stmt_Let(self, node):
        name, value, line = node.name, self.expr(node.value), node.line

        def run(env):
            result = value(env)
            names = env.vars
            if name in names:
                raise PebbleError('NameError', f'{name} is already declared', line)
            names[name] = result
        return run

    def stmt_FnDecl(self, node):
        name, line = node.name, node.line
        params, body = node.function.params, self.function_body(node.function)

        def run(env):
            names = env.vars
            if name in names:
                raise PebbleError('NameError', f'{name} is already declared', line)
            names[name] = Function(params, body, env, name)
        return run

    def stmt_Assign(self, node):
        name, value, line = node.name, self.expr(node.value), node.line

        def run(env):
            result = value(env)
            while env is not None:
                names = env.vars
                if name in names:
                    names[name] = result
                    return None
                env = env.parent
            raise PebbleError('NameError', f'undefined variable {name}', line)
        return run

    def stmt_IndexAssign(self, node):
        target, index, value, line = self.expr(node.target), self.expr(node.index), self.expr(node.value), node.line

        def run(env):
            container = target(env)
            key = index(env)
            result = value(env)
            kind = type(container)
            if kind is list:
                if type(key) is not int:
                    raise PebbleError('TypeError', f'list indices must be int, got {type_name(key)}', line)
                if not -len(container) <= key < len(container):
                    raise PebbleError('IndexError', 'list index out of range', line)
                container[key] = result
            elif kind is dict:
                check_key(key, line)
                container[key] = result
            else:
                raise PebbleError('TypeError', f'{type_name(container)} does not support item assignment', line)
        return run

    def stmt_ExprStmt(self, node):
        expr = self.expr(node.expr)

        def run(env):
            expr(env)
        return run

    def stmt_If(self, node):
        branches = [(self.expr(cond), self.block(block, True), line) for cond, block, line in node.branches]
        otherwise = self.block(node.otherwise, True) if node.otherwise is not None else None

        def run(env):
            for cond, block, line in branches:
                flag = cond(env)
                if flag is True:
                    return block(env)
                if flag is not False:
                    raise PebbleError('TypeError', f'condition must be bool, got {type_name(flag)}', line)
            if otherwise is not None:
                return otherwise(env)
            return None
        return run

    def stmt_While(self, node):
        cond, body, line = self.expr(node.condition), self.block(node.body, True), node.line

        def run(env):
            while True:
                flag = cond(env)
                if flag is not True:
                    if flag is False:
                        return None
                    raise PebbleError('TypeError', f'condition must be bool, got {type_name(flag)}', line)
                result = body(env)
                if result is not None:
                    if result is BREAK:
                        return None
                    if result is not CONTINUE:
                        return result
        return run

    def stmt_For(self, node):
        name, iterable, line = node.name, self.expr(node.iterable), node.line
        body = self.block(node.body, True)

        def run(env):
            source = iterable(env)
            kind = type(source)
            if kind is list or kind is dict:
                items = list(source)
            elif kind is str:
                items = source
            else:
                raise PebbleError('TypeError', f'cannot iterate over {type_name(source)}', line)
            for item in items:
                result = body(Env(env, {name: item}))
                if result is not None:
                    if result is BREAK:
                        return None
                    if result is not CONTINUE:
                        return result
            return None
        return run

    def stmt_Return(self, node):
        if node.value is None:
            def run(env):
                return (RETURN, None)
            return run
        value = self.expr(node.value)

        def run(env):
            return (RETURN, value(env))
        return run

    def stmt_Break(self, node):
        return lambda env: BREAK

    def stmt_Continue(self, node):
        return lambda env: CONTINUE

    def function_body(self, function: n.FnExpr):
        return self.block(function.body, False)

    # expressions --------------------------------------------------------------------
    def expr(self, node):
        return getattr(self, 'expr_' + type(node).__name__)(node)

    def expr_Const(self, node):
        value = node.value
        return lambda env: value

    def expr_Name(self, node):
        name, line = node.name, node.line

        def run(env):
            while env is not None:
                value = env.vars.get(name, MISSING)
                if value is not MISSING:
                    return value
                env = env.parent
            raise PebbleError('NameError', f'undefined variable {name}', line)
        return run

    def expr_ListLit(self, node):
        items = [self.expr(item) for item in node.items]
        return lambda env: [item(env) for item in items]

    def expr_MapLit(self, node):
        pairs = [(self.expr(k), self.expr(v), line) for k, v, line in node.pairs]

        def run(env):
            result = {}
            for key, value, line in pairs:
                k = key(env)
                v = value(env)
                check_key(k, line)
                result[k] = v
            return result
        return run

    def expr_FnExpr(self, node):
        params, body, name = node.params, self.function_body(node), node.name
        return lambda env: Function(params, body, env, name)

    def expr_Logical(self, node):
        left, right, line, op = self.expr(node.left), self.expr(node.right), node.line, node.op
        short = op == 'or'

        def run(env):
            a = left(env)
            if type(a) is not bool:
                raise PebbleError('TypeError', f'operands of {op} must be bool, got {type_name(a)}', line)
            if a is short:
                return a
            b = right(env)
            if type(b) is not bool:
                raise PebbleError('TypeError', f'operands of {op} must be bool, got {type_name(b)}', line)
            return b
        return run

    def expr_Unary(self, node):
        operand, line = self.expr(node.operand), node.line
        if node.op == 'not':
            def run(env):
                value = operand(env)
                if type(value) is not bool:
                    raise PebbleError('TypeError', f'operand of not must be bool, got {type_name(value)}', line)
                return not value
        else:
            def run(env):
                value = operand(env)
                if type(value) is not int:
                    raise PebbleError('TypeError', f'cannot negate {type_name(value)}', line)
                return -value
        return run

    def expr_Binary(self, node):
        left, right, line, op = self.expr(node.left), self.expr(node.right), node.line, node.op
        return BINARY[op](left, right, line)

    def expr_Call(self, node):
        callee, args, line = self.expr(node.callee), [self.expr(arg) for arg in node.args], node.line
        state = self.state
        count = len(args)

        def run(env):
            function = callee(env)
            values = [arg(env) for arg in args]
            if type(function) is Function:
                if function.arity != count:
                    raise wrong_arity(str(function.arity), count, line)
                if state.depth >= MAX_DEPTH:
                    raise PebbleError('RecursionError', 'maximum recursion depth exceeded', line)
                state.depth += 1
                try:
                    result = function.body(Env(function.env, dict(zip(function.params, values))))
                finally:
                    state.depth -= 1
                if result is None or result is BREAK or result is CONTINUE:
                    return None
                return result[1]
            if type(function) is Builtin:
                if count < function.low or (function.high is not None and count > function.high):
                    expected = str(function.low) if function.low == function.high else (
                        f'{function.low} to {function.high}' if function.high is not None
                        else f'at least {function.low}')
                    raise wrong_arity(expected, count, line)
                return function.call(values, line, state.out)
            raise PebbleError('TypeError', f'{type_name(function)} is not callable', line)
        return run

    def expr_Index(self, node):
        target, index, line = self.expr(node.target), self.expr(node.index), node.line

        def run(env):
            container = target(env)
            key = index(env)
            kind = type(container)
            if kind is list or kind is str:
                if type(key) is not int:
                    raise PebbleError('TypeError', f'{type_name(container)} indices must be int, got '
                                                   f'{type_name(key)}', line)
                try:
                    return container[key]
                except IndexError:
                    raise PebbleError('IndexError', f'{type_name(container)} index out of range', line) from None
            if kind is dict:
                check_key(key, line)
                value = container.get(key, MISSING)
                if value is MISSING:
                    raise PebbleError('KeyError', key_repr(key), line)
                return value
            raise PebbleError('TypeError', f'{type_name(container)} is not indexable', line)
        return run

    def expr_Slice(self, node):
        target, line = self.expr(node.target), node.line
        low = self.expr(node.low) if node.low is not None else None
        high = self.expr(node.high) if node.high is not None else None

        def run(env):
            container = target(env)
            a = low(env) if low is not None else None
            b = high(env) if high is not None else None
            if type(container) not in (list, str):
                raise PebbleError('TypeError', f'{type_name(container)} is not sliceable', line)
            for bound in (a, b):
                if bound is not None and type(bound) is not int:
                    raise PebbleError('TypeError', f'slice bounds must be int, got {type_name(bound)}', line)
            return container[a:b]
        return run

    def expr_MethodCall(self, node):
        target, name, line = self.expr(node.target), node.name, node.line
        args = [self.expr(arg) for arg in node.args]

        def run(env):
            value = target(env)
            return call_method(value, name, [arg(env) for arg in args], line)
        return run


# binary operators -----------------------------------------------------------------

def _type_error(verb, a, b, line):
    return PebbleError('TypeError', f'cannot {verb} {type_name(a)} and {type_name(b)}', line)


def _add(left, right, line):
    def run(env):
        a = left(env)
        b = right(env)
        kind = type(a)
        if kind is type(b) and (kind is int or kind is str or kind is list):
            return a + b
        raise _type_error('add', a, b, line)
    return run


def _sub(left, right, line):
    def run(env):
        a = left(env)
        b = right(env)
        if type(a) is int and type(b) is int:
            return a - b
        raise _type_error('subtract', a, b, line)
    return run


def _mul(left, right, line):
    def run(env):
        a = left(env)
        b = right(env)
        ka, kb = type(a), type(b)
        if ka is int and kb is int:
            return a * b
        if (ka is int and (kb is str or kb is list)) or (kb is int and (ka is str or ka is list)):
            return a * b
        raise _type_error('multiply', a, b, line)
    return run


def _div(left, right, line):
    def run(env):
        a = left(env)
        b = right(env)
        if type(a) is int and type(b) is int:
            if b == 0:
                raise PebbleError('ZeroDivisionError', 'division by zero', line)
            return a // b
        raise _type_error('divide', a, b, line)
    return run


def _mod(left, right, line):
    def run(env):
        a = left(env)
        b = right(env)
        if type(a) is int and type(b) is int:
            if b == 0:
                raise PebbleError('ZeroDivisionError', 'modulo by zero', line)
            return a % b
        raise _type_error('modulo', a, b, line)
    return run


def _comparison(op):
    def make(left, right, line):
        def run(env):
            a = left(env)
            b = right(env)
            ka = type(a)
            if ka is type(b) and (ka is int or ka is str):
                if op == '<':
                    return a < b
                if op == '<=':
                    return a <= b
                if op == '>':
                    return a > b
                return a >= b
            raise _type_error('compare', a, b, line)
        return run
    return make


def _less(left, right, line):
    def run(env):
        a = left(env)
        b = right(env)
        ka = type(a)
        if ka is type(b) and (ka is int or ka is str):
            return a < b
        raise _type_error('compare', a, b, line)
    return run


def _eq(left, right, line):
    def run(env):
        a = left(env)
        b = right(env)
        if type(a) is int and type(b) is int:
            return a == b
        return equal(a, b)
    return run


def _ne(left, right, line):
    def run(env):
        a = left(env)
        b = right(env)
        if type(a) is int and type(b) is int:
            return a != b
        return not equal(a, b)
    return run


BINARY = {'+': _add, '-': _sub, '*': _mul, '/': _div, '%': _mod, '==': _eq, '!=': _ne, '<': _less,
          '<=': _comparison('<='), '>': _comparison('>'), '>=': _comparison('>=')}


def execute(program: n.Block, out) -> None:
    state = State(out)
    run = Compiler(state).block(program, False)
    builtins = Env(None, dict(BUILTINS))
    run(Env(builtins))
