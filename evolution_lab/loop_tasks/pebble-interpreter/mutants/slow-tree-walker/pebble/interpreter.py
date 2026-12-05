"""Tree-walking evaluator for Pebble (visitor pattern)."""
from __future__ import annotations

from . import nodes as n
from .errors import PebbleError
from .runtime import (BUILTINS, Builtin, Function, call_method, check_key, equal, key_repr, type_name,
                      wrong_arity)

MAX_DEPTH = 1000


class BreakSignal(Exception):
    pass


class ContinueSignal(Exception):
    pass


class ReturnSignal(Exception):
    def __init__(self, value):
        super().__init__()
        self.value = value


class Environment:
    def __init__(self, parent=None):
        self.values = {}
        self.parent = parent

    def define(self, name, value, line):
        if name in self.values:
            raise PebbleError('NameError', f'{name} is already declared', line)
        self.values[name] = value

    def lookup(self, name, line):
        if name in self.values:
            return self.values[name]
        if self.parent is not None:
            return self.parent.lookup(name, line)
        raise PebbleError('NameError', f'undefined variable {name}', line)

    def assign(self, name, value, line):
        if name in self.values:
            self.values[name] = value
        elif self.parent is not None:
            self.parent.assign(name, value, line)
        else:
            raise PebbleError('NameError', f'undefined variable {name}', line)


class Interpreter:
    def __init__(self, out):
        self.out = out
        self.depth = 0
        self.builtins = Environment()
        for name, value in BUILTINS.items():
            self.builtins.values[name] = value
        self.globals = Environment(self.builtins)

    def run(self, program):
        for stmt in program.body:
            self.execute(stmt, self.globals)

    # statements -------------------------------------------------------------------
    def execute(self, node, env):
        method = getattr(self, 'exec_' + type(node).__name__)
        return method(node, env)

    def execute_block(self, block, env):
        for stmt in block.body:
            self.execute(stmt, env)

    def exec_Block(self, node, env):
        self.execute_block(node, Environment(env))

    def exec_Let(self, node, env):
        env.define(node.name, self.evaluate(node.value, env), node.line)

    def exec_FnDecl(self, node, env):
        env.define(node.name, Function(node.function.params, node.function.body, env, node.name), node.line)

    def exec_Assign(self, node, env):
        env.assign(node.name, self.evaluate(node.value, env), node.line)

    def exec_IndexAssign(self, node, env):
        container = self.evaluate(node.target, env)
        key = self.evaluate(node.index, env)
        value = self.evaluate(node.value, env)
        if isinstance(container, list) and not isinstance(container, bool):
            if type(key) is not int:
                raise PebbleError('TypeError', f'list indices must be int, got {type_name(key)}', node.line)
            if not -len(container) <= key < len(container):
                raise PebbleError('IndexError', 'list index out of range', node.line)
            container[key] = value
        elif isinstance(container, dict):
            check_key(key, node.line)
            container[key] = value
        else:
            raise PebbleError('TypeError', f'{type_name(container)} does not support item assignment', node.line)

    def exec_ExprStmt(self, node, env):
        self.evaluate(node.expr, env)

    def check_condition(self, value, line):
        if type(value) is not bool:
            raise PebbleError('TypeError', f'condition must be bool, got {type_name(value)}', line)
        return value

    def exec_If(self, node, env):
        for condition, block, line in node.branches:
            if self.check_condition(self.evaluate(condition, env), line):
                self.execute_block(block, Environment(env))
                return
        if node.otherwise is not None:
            self.execute_block(node.otherwise, Environment(env))

    def exec_While(self, node, env):
        while self.check_condition(self.evaluate(node.condition, env), node.line):
            try:
                self.execute_block(node.body, Environment(env))
            except BreakSignal:
                break
            except ContinueSignal:
                continue

    def exec_For(self, node, env):
        source = self.evaluate(node.iterable, env)
        if isinstance(source, (list, dict)):
            items = list(source)
        elif isinstance(source, str):
            items = list(source)
        else:
            raise PebbleError('TypeError', f'cannot iterate over {type_name(source)}', node.line)
        for item in items:
            scope = Environment(env)
            scope.define(node.name, item, node.line)
            try:
                self.execute_block(node.body, Environment(scope))
            except BreakSignal:
                break
            except ContinueSignal:
                continue

    def exec_Return(self, node, env):
        raise ReturnSignal(None if node.value is None else self.evaluate(node.value, env))

    def exec_Break(self, node, env):
        raise BreakSignal()

    def exec_Continue(self, node, env):
        raise ContinueSignal()

    # expressions -------------------------------------------------------------------
    def evaluate(self, node, env):
        method = getattr(self, 'eval_' + type(node).__name__)
        return method(node, env)

    def eval_Const(self, node, env):
        return node.value

    def eval_Name(self, node, env):
        return env.lookup(node.name, node.line)

    def eval_ListLit(self, node, env):
        return [self.evaluate(item, env) for item in node.items]

    def eval_MapLit(self, node, env):
        result = {}
        for key_node, value_node, line in node.pairs:
            key = self.evaluate(key_node, env)
            value = self.evaluate(value_node, env)
            check_key(key, line)
            result[key] = value
        return result

    def eval_FnExpr(self, node, env):
        return Function(node.params, node.body, env, node.name)

    def eval_Logical(self, node, env):
        left = self.evaluate(node.left, env)
        if type(left) is not bool:
            raise PebbleError('TypeError', f'operands of {node.op} must be bool, got {type_name(left)}', node.line)
        if node.op == 'and' and not left:
            return False
        if node.op == 'or' and left:
            return True
        right = self.evaluate(node.right, env)
        if type(right) is not bool:
            raise PebbleError('TypeError', f'operands of {node.op} must be bool, got {type_name(right)}', node.line)
        return right

    def eval_Unary(self, node, env):
        value = self.evaluate(node.operand, env)
        if node.op == 'not':
            if type(value) is not bool:
                raise PebbleError('TypeError', f'operand of not must be bool, got {type_name(value)}', node.line)
            return not value
        if type(value) is not int:
            raise PebbleError('TypeError', f'cannot negate {type_name(value)}', node.line)
        return -value

    def eval_Binary(self, node, env):
        left = self.evaluate(node.left, env)
        right = self.evaluate(node.right, env)
        return self.binary(node.op, left, right, node.line)

    def binary(self, op, left, right, line):
        lt, rt = type_name(left), type_name(right)
        if op == '+':
            if lt == rt and lt in ('int', 'string', 'list'):
                return left + right
            raise PebbleError('TypeError', f'cannot add {lt} and {rt}', line)
        if op == '-':
            if lt == 'int' and rt == 'int':
                return left - right
            raise PebbleError('TypeError', f'cannot subtract {lt} and {rt}', line)
        if op == '*':
            if lt == 'int' and rt in ('int', 'string', 'list') or rt == 'int' and lt in ('string', 'list'):
                return left * right
            raise PebbleError('TypeError', f'cannot multiply {lt} and {rt}', line)
        if op in ('/', '%'):
            if lt != 'int' or rt != 'int':
                verb = 'divide' if op == '/' else 'modulo'
                raise PebbleError('TypeError', f'cannot {verb} {lt} and {rt}', line)
            if right == 0:
                raise PebbleError('ZeroDivisionError', 'division by zero' if op == '/' else 'modulo by zero', line)
            return left // right if op == '/' else left % right
        if op == '==':
            return equal(left, right)
        if op == '!=':
            return not equal(left, right)
        if lt == rt and lt in ('int', 'string'):
            if op == '<':
                return left < right
            if op == '<=':
                return left <= right
            if op == '>':
                return left > right
            return left >= right
        raise PebbleError('TypeError', f'cannot compare {lt} and {rt}', line)

    def eval_Call(self, node, env):
        function = self.evaluate(node.callee, env)
        args = [self.evaluate(arg, env) for arg in node.args]
        return self.call(function, args, node.line)

    def call(self, function, args, line):
        if isinstance(function, Function):
            if len(args) != len(function.params):
                raise wrong_arity(str(len(function.params)), len(args), line)
            if self.depth >= MAX_DEPTH:
                raise PebbleError('RecursionError', 'maximum recursion depth exceeded', line)
            scope = Environment(function.env)
            for name, value in zip(function.params, args):
                scope.values[name] = value
            self.depth += 1
            try:
                self.execute_block(function.body, scope)
            except ReturnSignal as signal:
                return signal.value
            finally:
                self.depth -= 1
            return None
        if isinstance(function, Builtin):
            count = len(args)
            if count < function.low or (function.high is not None and count > function.high):
                expected = str(function.low) if function.low == function.high else f'{function.low} to {function.high}'
                raise wrong_arity(expected, count, line)
            return function.call(args, line, self.out)
        raise PebbleError('TypeError', f'{type_name(function)} is not callable', line)

    def eval_Index(self, node, env):
        container = self.evaluate(node.target, env)
        key = self.evaluate(node.index, env)
        if isinstance(container, (list, str)):
            if type(key) is not int:
                raise PebbleError('TypeError', f'{type_name(container)} indices must be int, got {type_name(key)}',
                                  node.line)
            if not -len(container) <= key < len(container):
                raise PebbleError('IndexError', f'{type_name(container)} index out of range', node.line)
            return container[key]
        if isinstance(container, dict):
            check_key(key, node.line)
            if key not in container:
                raise PebbleError('KeyError', key_repr(key), node.line)
            return container[key]
        raise PebbleError('TypeError', f'{type_name(container)} is not indexable', node.line)

    def eval_Slice(self, node, env):
        container = self.evaluate(node.target, env)
        low = None if node.low is None else self.evaluate(node.low, env)
        high = None if node.high is None else self.evaluate(node.high, env)
        if not isinstance(container, (list, str)):
            raise PebbleError('TypeError', f'{type_name(container)} is not sliceable', node.line)
        for bound in (low, high):
            if bound is not None and type(bound) is not int:
                raise PebbleError('TypeError', f'slice bounds must be int, got {type_name(bound)}', node.line)
        return container[low:high]

    def eval_MethodCall(self, node, env):
        target = self.evaluate(node.target, env)
        args = [self.evaluate(arg, env) for arg in node.args]
        return call_method(target, node.name, args, node.line)


def execute(program, out):
    Interpreter(out).run(program)
