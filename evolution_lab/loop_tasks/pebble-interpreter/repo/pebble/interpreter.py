"""Evaluator for Pebble (first draft: expressions, let, assignment, if, while, builtin calls)."""
from __future__ import annotations

from . import nodes as n
from .errors import PebbleError
from .runtime import BUILTINS, type_name


class Environment:
    def __init__(self, parent=None):
        self.values = {}
        self.parent = parent

    def lookup(self, name, line):
        env = self
        while env is not None:
            if name in env.values:
                return env.values[name]
            env = env.parent
        raise PebbleError('NameError', f'undefined variable {name}', line)


class Interpreter:
    def __init__(self, out):
        self.out = out
        self.globals = Environment()

    def run(self, program: n.Block):
        for stmt in program.body:
            self.execute(stmt, self.globals)

    def execute(self, node, env):
        if isinstance(node, n.Let):
            env.values[node.name] = self.evaluate(node.value, env)
        elif isinstance(node, n.Assign):
            target = env
            while target is not None and node.name not in target.values:
                target = target.parent
            if target is None:
                raise PebbleError('NameError', f'undefined variable {node.name}', node.line)
            target.values[node.name] = self.evaluate(node.value, env)
        elif isinstance(node, n.ExprStmt):
            self.evaluate(node.expr, env)
        elif isinstance(node, n.Block):
            inner = Environment(env)
            for stmt in node.body:
                self.execute(stmt, inner)
        elif isinstance(node, n.If):
            for condition, block, _ in node.branches:
                if self.evaluate(condition, env):
                    return self.execute(block, env)
            if node.otherwise is not None:
                self.execute(node.otherwise, env)
        elif isinstance(node, n.While):
            while self.evaluate(node.condition, env):
                self.execute(node.body, env)
        else:
            raise NotImplementedError(type(node).__name__)

    def evaluate(self, node, env):
        if isinstance(node, n.Const):
            return node.value
        if isinstance(node, n.Name):
            if node.name in BUILTINS:
                return BUILTINS[node.name]
            return env.lookup(node.name, node.line)
        if isinstance(node, n.ListLit):
            return [self.evaluate(item, env) for item in node.items]
        if isinstance(node, n.Binary):
            a, b = self.evaluate(node.left, env), self.evaluate(node.right, env)
            op = node.op
            try:
                if op == '+':
                    return a + b
                if op == '-':
                    return a - b
                if op == '*':
                    return a * b
                if op == '/':
                    return int(a / b)
                if op == '%':
                    return a % b
                if op == '==':
                    return a == b
                if op == '!=':
                    return a != b
                if op == '<':
                    return a < b
                if op == '<=':
                    return a <= b
                if op == '>':
                    return a > b
                if op == '>=':
                    return a >= b
            except TypeError:
                raise PebbleError('TypeError', f'cannot apply {op} to {type_name(a)} and {type_name(b)}',
                                  node.line) from None
        if isinstance(node, n.Logical):
            a = self.evaluate(node.left, env)
            if node.op == 'and':
                return a and self.evaluate(node.right, env)
            return a or self.evaluate(node.right, env)
        if isinstance(node, n.Unary):
            value = self.evaluate(node.operand, env)
            return (not value) if node.op == 'not' else -value
        if isinstance(node, n.Index):
            return self.evaluate(node.target, env)[self.evaluate(node.index, env)]
        if isinstance(node, n.Call):
            function = self.evaluate(node.callee, env)
            args = [self.evaluate(arg, env) for arg in node.args]
            return function(args, node.line, self.out)
        raise NotImplementedError(type(node).__name__)


def execute(program, out):
    Interpreter(out).run(program)
