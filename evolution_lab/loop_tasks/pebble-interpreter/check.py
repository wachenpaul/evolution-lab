"""Hidden check for pebble-interpreter.

Random well-typed Pebble programs are generated together with an equivalent Python program; the Python
program runs here (trusted side) and its output is the expected output. Hand-written programs cover errors,
scoping, closures, big integers, recursion limits and performance (expected output written by hand or by a
Python twin).
"""
from __future__ import annotations

import sys

sys.set_int_max_str_digits(0)

OR, AND, NOT, CMP, ADD, MUL, UNARY, ATOM = range(1, 9)
WORDS = ['apple', 'Banana', 'cherry pie', 'a-b-c', '', 'x', 'hello world', 'tab\there', 'quote"d', 'back\\slash',
         'new\nline', ' padded ', 'MiXeD', 'zz', 'a,b,,c']
SEPARATORS = [',', '-', ' ', 'a', 'll', ', ']

PRELUDE = r'''
OUT = []
def pb_repr(v):
    if v is True: return 'true'
    if v is False: return 'false'
    if v is None: return 'nil'
    if type(v) is int: return str(v)
    if type(v) is str:
        return '"' + v.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\t', '\\t') + '"'
    if type(v) is list: return '[' + ', '.join(pb_repr(x) for x in v) + ']'
    if type(v) is dict: return '{' + ', '.join(pb_repr(k) + ': ' + pb_repr(x) for k, x in v.items()) + '}'
    raise TypeError(v)
def pb_str(v):
    return v if type(v) is str else pb_repr(v)
def pb_print(*args):
    OUT.append(' '.join(pb_str(a) for a in args) + '\n')
def pb_index(xs, x):
    return xs.index(x) if x in xs else -1
def pb_type(v):
    if type(v) is bool: return 'bool'
    if type(v) is int: return 'int'
    if type(v) is str: return 'string'
    if v is None: return 'nil'
    if type(v) is list: return 'list'
    return 'map'
'''


def pb_string(text: str) -> str:
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\t', '\\t') + '"'


class Expr:
    __slots__ = ('pb', 'py', 'prec')

    def __init__(self, pb, py, prec):
        self.pb, self.py, self.prec = pb, py, prec


def wrap(expr: Expr, level: int) -> tuple[str, str]:
    if expr.prec < level:
        return f'({expr.pb})', f'({expr.py})'
    return expr.pb, expr.py


def binary(left: Expr, op: str, right: Expr, level: int, py_op: str | None = None) -> Expr:
    lp, ly = wrap(left, level + 1 if level == CMP else level)  # comparisons do not chain
    rp, ry = wrap(right, level + 1)
    return Expr(f'{lp} {op} {rp}', f'{ly} {py_op or op} {ry}', level)


def postfix(target: Expr) -> tuple[str, str]:
    return wrap(target, ATOM)


class Program:
    """Generates a Pebble program and its Python twin line by line."""

    def __init__(self, rng):
        self.rng = rng
        self.pb: list[str] = []
        self.py: list[str] = []
        self.scopes: list[dict] = [{}]
        self.counter = 0
        self.functions: list[tuple[str, int]] = []   # (name, arity) of int -> int helpers
        self.closures: list[tuple[str, str]] = []     # (name, kind) of closure values: 'unary' int -> int, 'thunk'
        self.indent = 0
        self.in_function = False
        self.loop_depth = 0

    # bookkeeping ---------------------------------------------------------------------
    def fresh(self, prefix: str) -> str:
        self.counter += 1
        return f'{prefix}{self.counter}'

    def emit(self, pb: str, py: str | None) -> None:
        self.pb.append('    ' * self.indent + pb)
        if py is not None:
            self.py.append('    ' * self.indent + py)

    def line(self) -> int:
        return len(self.pb) + 1

    def declare(self, name: str, type_: str) -> None:
        self.scopes[-1][name] = type_

    def variables(self, type_: str) -> list[str]:
        return [name for scope in self.scopes for name, kind in scope.items() if kind == type_]

    def push_scope(self):
        self.scopes.append({})
        self.indent += 1

    def pop_scope(self):
        self.scopes.pop()
        self.indent -= 1

    # expressions ----------------------------------------------------------------------
    def gen(self, type_: str, depth: int) -> Expr:
        return getattr(self, 'gen_' + type_)(depth)

    def var_or(self, type_, fallback):
        names = self.variables(type_)
        if names and self.rng.random() < 0.7:
            name = self.rng.choice(names)
            return Expr(name, name, ATOM)
        return fallback()

    def int_literal(self) -> Expr:
        rng = self.rng
        value = rng.choice([rng.randint(0, 20), rng.randint(0, 20), rng.randint(-30, 100), 10 ** rng.randint(10, 30)])
        if value < 0:
            return Expr(f'-{-value}', f'-{-value}', UNARY)
        return Expr(str(value), str(value), ATOM)

    def nonzero(self, depth) -> Expr:
        rng = self.rng
        roll = rng.random()
        if roll < 0.5:
            value = rng.choice([1, 2, 3, 4, 5, 7, 10, -1, -2, -3, -7])
            return Expr(str(value), str(value), ATOM) if value > 0 else Expr(f'-{-value}', f'-{-value}', UNARY)
        inner = self.gen_int(depth - 1)
        modulus = rng.choice([3, 5, 9])
        a, b = wrap(inner, MUL)
        return Expr(f'({a} % {modulus} + 1)', f'({b} % {modulus} + 1)', ATOM)

    def gen_int(self, depth: int) -> Expr:
        rng = self.rng
        if depth <= 0:
            return self.var_or('int', self.int_literal)
        kind = rng.choices(['leaf', 'add', 'mul', 'div', 'neg', 'len', 'find', 'call', 'closure', 'get', 'index_of',
                            'int_str'], [4, 4, 2, 2, 1, 2, 1, 2, 1, 1, 1, 1])[0]
        if kind == 'leaf':
            return self.gen_int(0)
        if kind == 'add':
            return binary(self.gen_int(depth - 1), rng.choice(['+', '-']), self.gen_int(depth - 1), ADD)
        if kind == 'mul':
            factor = str(rng.randint(0, 12))
            return binary(self.gen_int(depth - 1), '*', Expr(factor, factor, ATOM), MUL)
        if kind == 'div':
            op = rng.choice(['/', '%'])
            return binary(self.gen_int(depth - 1), op, self.nonzero(depth), MUL, '//' if op == '/' else '%')
        if kind == 'neg':
            inner = self.gen_int(depth - 1)
            a, b = wrap(inner, UNARY)
            if a.startswith('-'):
                a, b = f'({a})', f'({b})'
            return Expr(f'-{a}', f'-{b}', UNARY)
        if kind == 'len':
            type_ = rng.choice(['str', 'list', 'slist', 'map'])
            inner = self.gen(type_, depth - 1)
            return Expr(f'len({inner.pb})', f'len({inner.py})', ATOM)
        if kind == 'find':
            target = self.gen_str(depth - 1)
            a, b = postfix(target)
            needle = self.gen_str(0)
            return Expr(f'{a}.find({needle.pb})', f'{b}.find({needle.py})', ATOM)
        if kind == 'call' and self.functions:
            name, arity = rng.choice(self.functions)
            args = [self.gen_int(depth - 1) for _ in range(arity)]
            return Expr(f'{name}({", ".join(a.pb for a in args)})', f'{name}({", ".join(a.py for a in args)})',
                        ATOM)
        if kind == 'closure':
            unary = [name for name, kind_ in self.closures if kind_ == 'unary']
            if unary:
                name = rng.choice(unary)
                arg = self.gen_int(depth - 1)
                return Expr(f'{name}({arg.pb})', f'{name}({arg.py})', ATOM)
        if kind == 'get':
            target = self.gen_map(depth - 1)
            a, b = postfix(target)
            key = self.gen_str(0)
            default = self.gen_int(0)
            return Expr(f'{a}.get({key.pb}, {default.pb})', f'{b}.get({key.py}, {default.py})', ATOM)
        if kind == 'index_of':
            target = self.gen_list(depth - 1)
            a, b = postfix(target)
            item = self.gen_int(0)
            return Expr(f'{a}.index_of({item.pb})', f'pb_index({b}, {item.py})', ATOM)
        if kind == 'int_str':
            inner = self.gen_int(depth - 1)
            return Expr(f'int(str({inner.pb}))', f'int(pb_str({inner.py}))', ATOM)
        return self.gen_int(0)

    def str_literal(self) -> Expr:
        word = self.rng.choice(WORDS)
        return Expr(pb_string(word), repr(word), ATOM)

    def gen_str(self, depth: int) -> Expr:
        rng = self.rng
        if depth <= 0:
            return self.var_or('str', self.str_literal)
        kind = rng.choices(['leaf', 'concat', 'repeat', 'str', 'method', 'slice', 'join', 'type'],
                           [4, 3, 1, 2, 3, 2, 1, 1])[0]
        if kind == 'leaf':
            return self.gen_str(0)
        if kind == 'concat':
            return binary(self.gen_str(depth - 1), '+', self.gen_str(depth - 1), ADD)
        if kind == 'repeat':
            count = rng.randint(-1, 3)
            literal = Expr(str(count), str(count), ATOM) if count >= 0 else Expr('-1', '-1', UNARY)
            return binary(self.gen_str(depth - 1), '*', literal, MUL)
        if kind == 'str':
            inner = self.gen(rng.choice(['int', 'int', 'list', 'bool', 'map', 'slist']), depth - 1)
            return Expr(f'str({inner.pb})', f'pb_str({inner.py})', ATOM)
        if kind == 'method':
            target = self.gen_str(depth - 1)
            a, b = postfix(target)
            method = rng.choice(['upper', 'lower', 'trim', 'replace'])
            if method == 'replace':
                old = rng.choice(['a', 'e', ' ', 'll', 'zz', '-'])
                new = self.gen_str(0)
                return Expr(f'{a}.replace({pb_string(old)}, {new.pb})', f'{b}.replace({old!r}, {new.py})', ATOM)
            py_method = {'trim': "strip(' \\t\\n\\r')"}.get(method, method + '()')
            return Expr(f'{a}.{method}()', f'{b}.{py_method}', ATOM)
        if kind == 'slice':
            target = self.gen_str(depth - 1)
            a, b = postfix(target)
            low, high = self.slice_bounds()
            return Expr(f'{a}[{low}:{high}]', f'{b}[{low}:{high}]', ATOM)
        if kind == 'join':
            target = self.gen_slist(depth - 1)
            a, b = postfix(target)
            sep = rng.choice(SEPARATORS)
            return Expr(f'{a}.join({pb_string(sep)})', f'{sep!r}.join({b})', ATOM)
        inner = self.gen(rng.choice(['int', 'str', 'bool', 'list', 'map']), depth - 1)
        return Expr(f'type({inner.pb})', f'pb_type({inner.py})', ATOM)

    def slice_bounds(self):
        rng = self.rng
        def bound():
            roll = rng.random()
            if roll < 0.25:
                return ''
            return str(rng.randint(-6, 8))
        low, high = bound(), bound()
        return low, high

    def gen_bool(self, depth: int) -> Expr:
        rng = self.rng
        if depth <= 0:
            if rng.random() < 0.3:
                value = rng.choice([True, False])
                return Expr('true' if value else 'false', str(value), ATOM)
            return self.var_or('bool', lambda: self.compare(0))
        kind = rng.choices(['leaf', 'cmp', 'and', 'or', 'not', 'contains', 'has', 'strpred', 'eq'],
                           [2, 5, 2, 2, 1, 1, 1, 1, 1])[0]
        if kind == 'leaf':
            return self.gen_bool(0)
        if kind == 'cmp':
            return self.compare(depth - 1)
        if kind in ('and', 'or'):
            level = AND if kind == 'and' else OR
            return binary(self.gen_bool(depth - 1), kind, self.gen_bool(depth - 1), level)
        if kind == 'not':
            a, b = wrap(self.gen_bool(depth - 1), NOT)
            return Expr(f'not {a}', f'not {b}', NOT)
        if kind == 'contains':
            target = self.gen_list(depth - 1)
            a, b = postfix(target)
            item = self.gen_int(0)
            return Expr(f'{a}.contains({item.pb})', f'({item.py} in {b})', ATOM)
        if kind == 'has':
            target = self.gen_map(depth - 1)
            a, b = postfix(target)
            key = self.gen_str(0)
            return Expr(f'{a}.has({key.pb})', f'({key.py} in {b})', ATOM)
        if kind == 'strpred':
            target = self.gen_str(depth - 1)
            a, b = postfix(target)
            other = self.gen_str(0)
            method = rng.choice(['starts_with', 'ends_with', 'contains'])
            if method == 'contains':
                return Expr(f'{a}.contains({other.pb})', f'({other.py} in {b})', ATOM)
            py_method = 'startswith' if method == 'starts_with' else 'endswith'
            return Expr(f'{a}.{method}({other.pb})', f'{b}.{py_method}({other.py})', ATOM)
        type_ = rng.choice(['list', 'map', 'slist', 'bool'])
        op = rng.choice(['==', '!='])
        return binary(self.gen(type_, depth - 1), op, self.gen(type_, 0), CMP)

    def compare(self, depth: int) -> Expr:
        rng = self.rng
        op = rng.choice(['<', '<=', '>', '>=', '==', '!='])
        if rng.random() < 0.3:
            return binary(self.gen_str(depth), op, self.gen_str(0), CMP)
        return binary(self.gen_int(depth), op, self.gen_int(0), CMP)

    def gen_list(self, depth: int) -> Expr:
        rng = self.rng
        if depth <= 0:
            return self.var_or('list', lambda: self.list_literal(0))
        kind = rng.choices(['leaf', 'literal', 'concat', 'range', 'slice', 'copy', 'values', 'repeat', 'apply'],
                           [4, 2, 2, 2, 2, 1, 1, 1, 1])[0]
        if kind == 'leaf':
            return self.gen_list(0)
        if kind == 'literal':
            return self.list_literal(depth - 1)
        if kind == 'concat':
            return binary(self.gen_list(depth - 1), '+', self.gen_list(0), ADD)
        if kind == 'range':
            args = [str(rng.randint(-3, 3)), str(rng.randint(0, 12))]
            if rng.random() < 0.3:
                args.append(rng.choice(['2', '3', '-1', '-2']))
                if args[2].startswith('-'):
                    args[0], args[1] = args[1], args[0]
            elif rng.random() < 0.3:
                args = args[1:]
            text = ', '.join(args)
            return Expr(f'range({text})', f'list(range({text}))', ATOM)
        if kind == 'slice':
            target = self.gen_list(depth - 1)
            a, b = postfix(target)
            low, high = self.slice_bounds()
            return Expr(f'{a}[{low}:{high}]', f'{b}[{low}:{high}]', ATOM)
        if kind == 'copy':
            a, b = postfix(self.gen_list(depth - 1))
            return Expr(f'{a}.copy()', f'list({b})', ATOM)
        if kind == 'values':
            a, b = postfix(self.gen_map(depth - 1))
            return Expr(f'{a}.values()', f'list({b}.values())', ATOM)
        if kind == 'repeat':
            count = rng.randint(0, 3)
            return binary(self.gen_list(depth - 1), '*', Expr(str(count), str(count), ATOM), MUL)
        if kind == 'apply' and any(k == 'unary' for _, k in self.closures) and self.variables('fn_apply'):
            name = rng.choice([n for n, k in self.closures if k == 'unary'])
            apply = rng.choice(self.variables('fn_apply'))
            inner = self.gen_list(depth - 1)
            return Expr(f'{apply}({name}, {inner.pb})', f'{apply}({name}, {inner.py})', ATOM)
        return self.list_literal(depth - 1)

    def list_literal(self, depth: int) -> Expr:
        items = [self.gen_int(depth) for _ in range(self.rng.randint(0, 4))]
        return Expr('[' + ', '.join(i.pb for i in items) + ']', '[' + ', '.join(i.py for i in items) + ']', ATOM)

    def gen_slist(self, depth: int) -> Expr:
        rng = self.rng
        roll = rng.random()
        if depth <= 0 or roll < 0.4:
            def literal():
                items = [self.str_literal() for _ in range(rng.randint(0, 3))]
                return Expr('[' + ', '.join(i.pb for i in items) + ']', '[' + ', '.join(i.py for i in items) + ']',
                            ATOM)
            return self.var_or('slist', literal)
        if roll < 0.7:
            a, b = postfix(self.gen_str(depth - 1))
            sep = rng.choice(SEPARATORS)
            return Expr(f'{a}.split({pb_string(sep)})', f'{b}.split({sep!r})', ATOM)
        a, b = postfix(self.gen_map(depth - 1))
        return Expr(f'{a}.keys()', f'list({b}.keys())', ATOM)

    def gen_map(self, depth: int) -> Expr:
        rng = self.rng

        def literal():
            keys = rng.sample(['a', 'b', 'k', 'zz', 'apple', 'x y'], rng.randint(0, 4))
            if keys and rng.random() < 0.2:
                keys.append(keys[0])  # duplicate key: the later value wins, position of the first stays
            values = [self.gen_int(max(depth - 1, 0)) for _ in keys]
            return Expr('{' + ', '.join(f'{pb_string(k)}: {v.pb}' for k, v in zip(keys, values)) + '}',
                        '{' + ', '.join(f'{k!r}: {v.py}' for k, v in zip(keys, values)) + '}', ATOM)
        return self.var_or('map', literal)

    # statements ------------------------------------------------------------------------
    def statements(self, count: int, depth: int) -> None:
        for _ in range(count):
            self.statement(depth)

    def statement(self, depth: int) -> None:
        rng = self.rng
        kinds = ['let', 'let', 'assign', 'print', 'print', 'mutate', 'if', 'for', 'while']
        weights = [3, 2, 3, 4, 2, 3, 2 if depth > 0 else 0, 2 if depth > 0 else 0, 1 if depth > 0 else 0]
        if self.loop_depth:
            kinds += ['break']
            weights += [1]
        kind = rng.choices(kinds, weights)[0]
        getattr(self, 'stmt_' + kind)(depth)

    def stmt_let(self, depth):
        type_ = self.rng.choice(['int', 'int', 'str', 'bool', 'list', 'slist', 'map'])
        value = self.gen(type_, self.rng.randint(0, 2))
        name = self.fresh({'int': 'n', 'str': 's', 'bool': 'b', 'list': 'xs', 'slist': 'ws', 'map': 'm'}[type_])
        self.emit(f'let {name} = {value.pb};', f'{name} = {value.py}')
        self.declare(name, type_)

    def stmt_assign(self, depth):
        rng = self.rng
        # inside loops only scalars are reassigned, so values cannot grow exponentially
        type_ = rng.choice(['int', 'bool'] if self.loop_depth else ['int', 'int', 'str', 'list', 'map', 'bool'])
        names = self.variables(type_)
        if not names:
            return self.stmt_let(depth)
        name = rng.choice(names)
        value = self.gen(type_, rng.randint(0, 2))
        self.emit(f'{name} = {value.pb};', f'{name} = {value.py}')

    def stmt_print(self, depth):
        rng = self.rng
        args = [self.gen(rng.choice(['int', 'int', 'str', 'bool', 'list', 'slist', 'map']), rng.randint(0, 2))
                for _ in range(rng.randint(0, 3))]
        self.emit(f'print({", ".join(a.pb for a in args)});', f'pb_print({", ".join(a.py for a in args)})')

    def stmt_mutate(self, depth):
        rng = self.rng
        lists, maps, slists = self.variables('list'), self.variables('map'), self.variables('slist')
        options = []
        if lists:
            options += ['push', 'pop', 'setitem', 'sort', 'reverse', 'insert', 'index']
        if maps:
            options += ['mapset', 'mapset', 'remove']
        if slists:
            options += ['ssort', 'spush']
        if not options:
            return self.stmt_let(depth)
        kind = rng.choice(options)
        if kind in ('push', 'pop', 'setitem', 'sort', 'reverse', 'insert', 'index'):
            name = rng.choice(lists)
        elif kind in ('ssort', 'spush'):
            name = rng.choice(slists)
        else:
            name = rng.choice(maps)
        if kind == 'push':
            value = self.gen_int(1)
            self.emit(f'{name}.push({value.pb});', f'{name}.append({value.py})')
        elif kind == 'spush':
            value = self.gen_str(1)
            self.emit(f'{name}.push({value.pb});', f'{name}.append({value.py})')
        elif kind == 'pop':
            self.emit(f'if len({name}) > 0 {{ print({name}.pop()); }}',
                      f'if len({name}) > 0: pb_print({name}.pop())')
        elif kind == 'setitem':
            index = self.gen_int(1)
            value = self.gen_int(1)
            a, b = wrap(index, MUL)
            self.emit(f'if len({name}) > 0 {{ {name}[{a} % len({name})] = {value.pb}; }}',
                      f'if len({name}) > 0: {name}[{b} % len({name})] = {value.py}')
        elif kind == 'index':
            offset = rng.randint(1, 3)
            self.emit(f'if len({name}) >= {offset} {{ print({name}[-{offset}], {name}[{offset - 1}]); }}',
                      f'if len({name}) >= {offset}: pb_print({name}[-{offset}], {name}[{offset - 1}])')
        elif kind in ('sort', 'ssort'):
            self.emit(f'{name}.sort();', f'{name}.sort()')
        elif kind == 'reverse':
            self.emit(f'{name}.reverse();', f'{name}.reverse()')
        elif kind == 'insert':
            position = rng.randint(-3, 5)
            value = self.gen_int(0)
            self.emit(f'{name}.insert({position}, {value.pb});', f'{name}.insert({position}, {value.py})')
        elif kind == 'mapset':
            key = self.gen_str(1)
            value = self.gen_int(1)
            self.emit(f'{name}[{key.pb}] = {value.pb};', f'{name}[{key.py}] = {value.py}')
        else:
            key = rng.choice(['a', 'b', 'k', 'zz', 'apple'])
            self.emit(f'if {name}.has({pb_string(key)}) {{ print({name}.remove({pb_string(key)})); }}',
                      f'if {key!r} in {name}: pb_print({name}.pop({key!r}))')

    def stmt_if(self, depth):
        rng = self.rng
        condition = self.gen_bool(2)
        self.emit(f'if {condition.pb} {{', f'if {condition.py}:')
        self.body(depth)
        for _ in range(rng.choice([0, 0, 1, 2])):
            condition = self.gen_bool(1)
            self.emit(f'}} elif {condition.pb} {{', f'elif {condition.py}:')
            self.body(depth)
        if rng.random() < 0.5:
            self.emit('} else {', 'else:')
            self.body(depth)
        self.emit('}', None)

    def body(self, depth, setup=None):
        self.push_scope()
        if setup:
            setup()
        before = len(self.py)
        self.statements(self.rng.randint(1, 3), depth - 1)
        if len(self.py) == before:
            self.emit('', 'pass')
            self.pb.pop()
        self.pop_scope()

    def stmt_for(self, depth):
        rng = self.rng
        kind = rng.choice(['range', 'list', 'slist', 'map', 'str'])
        var = self.fresh('i')
        if kind == 'range':
            source = self.gen_list(0) if rng.random() < 0.3 else None
            stop = rng.randint(0, 6)
            pb_source, py_source, var_type = f'range({stop})', f'range({stop})', 'int'
            if source is not None:
                pb_source, py_source = source.pb, f'list({source.py})'
        elif kind == 'list':
            source = self.gen_list(1)
            pb_source, py_source, var_type = source.pb, f'list({source.py})', 'int'
        elif kind == 'slist':
            source = self.gen_slist(1)
            pb_source, py_source, var_type = source.pb, f'list({source.py})', 'str'
        elif kind == 'map':
            source = self.gen_map(1)
            pb_source, py_source, var_type = source.pb, f'list({source.py}.keys())', 'str'
        else:
            source = self.gen_str(1)
            pb_source, py_source, var_type = source.pb, source.py, 'str'
        self.emit(f'for {var} in {pb_source} {{', f'for {var} in {py_source}:')
        self.loop_depth += 1
        self.body(depth, lambda: self.declare(var, var_type))
        self.loop_depth -= 1
        self.emit('}', None)

    def stmt_while(self, depth):
        counter = self.fresh('w')
        limit = self.rng.randint(0, 6)
        self.emit(f'let {counter} = 0;', f'{counter} = 0')
        self.declare(counter, 'int_fixed')
        self.emit(f'while {counter} < {limit} {{', f'while {counter} < {limit}:')
        self.loop_depth += 1
        self.push_scope()
        self.emit(f'{counter} = {counter} + 1;', f'{counter} = {counter} + 1')
        self.statements(self.rng.randint(1, 3), depth - 1)
        self.pop_scope()
        self.loop_depth -= 1
        self.emit('}', None)

    def stmt_break(self, depth):
        condition = self.gen_bool(1)
        word = self.rng.choice(['break', 'continue'])
        self.emit(f'if {condition.pb} {{ {word}; }}', f'if {condition.py}: {word}')

    # top level -------------------------------------------------------------------------
    def helper_functions(self):
        rng = self.rng
        templates = list(FUNCTION_TEMPLATES)
        rng.shuffle(templates)
        for pb, py, arity in templates[:rng.randint(1, 3)]:
            name = self.fresh('f')
            for line in pb.format(name=name).split('\n'):
                self.emit(line, None)
            for line in py.format(name=name).split('\n'):
                self.py.append(line)
            self.functions.append((name, arity))

    def closure_setup(self):
        rng = self.rng
        roll = rng.random()
        if roll < 0.35:
            maker = self.fresh('make_adder')
            self.emit(f'fn {maker}(n) {{ return fn(x) {{ return x + n * 2; }}; }}', f'def {maker}(n):')
            self.py.append('    return lambda x: x + n * 2')
            for _ in range(rng.randint(1, 2)):
                name = self.fresh('add')
                amount = self.gen_int(1)
                self.emit(f'let {name} = {maker}({amount.pb});', f'{name} = {maker}({amount.py})')
                self.closures.append((name, 'unary'))
        elif roll < 0.7:
            maker = self.fresh('make_counter')
            self.emit(f'fn {maker}(start, step) {{', f'def {maker}(start, step):')
            self.emit('    let count = start;', '    count = start')
            self.emit('    return fn(x) { count = count + step; return count + x; };', '    def inner(x):')
            self.py.append('        nonlocal count')
            self.py.append('        count = count + step')
            self.py.append('        return count + x')
            self.py.append('    return inner')
            self.emit('}', None)
            name = self.fresh('counter')
            arguments = f'{rng.randint(-5, 5)}, {rng.randint(1, 4)}'
            self.emit(f'let {name} = {maker}({arguments});', f'{name} = {maker}({arguments})')
            self.closures.append((name, 'unary'))
        else:
            name = self.fresh('square')
            self.emit(f'let {name} = fn(v) {{ return v * v - 1; }};', f'{name} = lambda v: v * v - 1')
            self.closures.append((name, 'unary'))
        if rng.random() < 0.5:
            apply = self.fresh('apply_all')
            self.emit(f'fn {apply}(f, items) {{ let out = []; for item in items {{ out.push(f(item)); }} '
                      f'return out; }}', f'def {apply}(f, items):')
            self.py.append('    return [f(item) for item in list(items)]')
            self.declare(apply, 'fn_apply')
        if rng.random() < 0.4:
            thunks = self.fresh('thunks')
            count = rng.randint(1, 4)
            self.emit(f'let {thunks} = [];', f'{thunks} = []')
            self.emit(f'for k in range({count}) {{ {thunks}.push(fn() {{ return k * 10 + {count}; }}); }}',
                      f'for k in range({count}): {thunks}.append((lambda k: lambda: k * 10 + {count})(k))')
            self.emit(f'for t in {thunks} {{ print(t()); }}', f'for t in list({thunks}): pb_print(t())')


FUNCTION_TEMPLATES = [
    ('fn {name}(n) {{\n    if n <= 1 {{ return 1; }}\n    if n > 25 {{ return {name}(n % 25); }}\n'
     '    return n * {name}(n - 1);\n}}',
     'def {name}(n):\n    if n <= 1: return 1\n    if n > 25: return {name}(n % 25)\n    return n * {name}(n - 1)', 1),
    ('fn {name}(a, b) {{\n    a = a % 1000;\n    if b == 0 {{ return a; }}\n    return {name}(b, a % b);\n}}',
     'def {name}(a, b):\n    a = a % 1000\n    if b == 0: return a\n    return {name}(b, a % b)', 2),
    ('fn {name}(n) {{\n    let total = 0;\n    let rest = n;\n    if rest < 0 {{ rest = -rest; }}\n'
     '    while rest > 0 {{ total = total + rest % 10; rest = rest / 10; }}\n    return total;\n}}',
     'def {name}(n):\n    total = 0\n    rest = n\n    if rest < 0: rest = -rest\n'
     '    while rest > 0:\n        total = total + rest % 10\n        rest = rest // 10\n    return total', 1),
    ('fn {name}(n) {{\n    let a = 0;\n    let b = 1;\n    for i in range(n % 40) {{ let t = a + b; a = b; b = t; }}\n'
     '    return a;\n}}',
     'def {name}(n):\n    a = 0\n    b = 1\n    for i in range(n % 40):\n        t = a + b\n        a = b\n        b = t\n'
     '    return a', 1),
    ('fn {name}(x, y) {{\n    if x > y {{ return x - y; }} elif x == y {{ return 0; }}\n    return y * 2 - x;\n}}',
     'def {name}(x, y):\n    if x > y: return x - y\n    elif x == y: return 0\n    return y * 2 - x', 2),
    ('fn {name}(n) {{\n    let steps = 0;\n    let v = n % 50 + 51;\n    while v != 1 {{\n'
     '        if v % 2 == 0 {{ v = v / 2; }} else {{ v = 3 * v + 1; }}\n        steps = steps + 1;\n    }}\n'
     '    return steps;\n}}',
     'def {name}(n):\n    steps = 0\n    v = n % 50 + 51\n    while v != 1:\n'
     '        if v % 2 == 0: v = v // 2\n        else: v = 3 * v + 1\n        steps = steps + 1\n    return steps', 1),
]


ERRORS = ['div', 'mod', 'add', 'sub', 'index', 'sindex', 'key', 'name', 'cond', 'call', 'arity', 'not', 'compare',
          'method', 'int', 'and', 'inside', 'recursion', 'neg', 'iterate', 'assign']


def plant_error(program: Program) -> str:
    """Append a failing statement; returns the expected error line (without the newline)."""
    rng = program.rng
    kind = rng.choice(ERRORS)
    line = program.line()
    ints, strs, lists = program.variables('int'), program.variables('str'), program.variables('list')
    maps = program.variables('map')
    some_int = rng.choice(ints) if ints else '7'
    if kind == 'div':
        program.emit(f'print(1 + {some_int} / ({some_int} - {some_int}));', None)
        return f'line {line}: ZeroDivisionError: division by zero'
    if kind == 'mod':
        program.emit(f'let oops = {some_int} % 0;', None)
        return f'line {line}: ZeroDivisionError: modulo by zero'
    if kind == 'add':
        other = rng.choice(strs) if strs else '"s"'
        program.emit(f'print({some_int} + {other});', None)
        return f'line {line}: TypeError: cannot add int and string'
    if kind == 'sub':
        target = rng.choice(lists) if lists else '[1]'
        program.emit(f'print({target} - 1);', None)
        return f'line {line}: TypeError: cannot subtract list and int'
    if kind == 'index' and lists:
        name = rng.choice(lists)
        program.emit(f'print({name}[len({name}) + {rng.randint(0, 3)}]);', None)
        return f'line {line}: IndexError: list index out of range'
    if kind == 'sindex' and strs:
        name = rng.choice(strs)
        program.emit(f'print({name}[-len({name}) - 1]);', None)
        return f'line {line}: IndexError: string index out of range'
    if kind == 'key' and maps:
        name = rng.choice(maps)
        program.emit(f'print({name}["no such key"]);', None)
        return f'line {line}: KeyError: "no such key"'
    if kind == 'name':
        program.emit('print(undefined_value + 1);', None)
        return f'line {line}: NameError: undefined variable undefined_value'
    if kind == 'cond':
        program.emit(f'if {some_int} {{ print("unreachable"); }}', None)
        return f'line {line}: TypeError: condition must be bool, got int'
    if kind == 'call':
        target = rng.choice(strs) if strs else '"text"'
        program.emit(f'{target}(1);', None)
        return f'line {line}: TypeError: string is not callable'
    if kind == 'arity' and program.functions:
        name, arity = rng.choice(program.functions)
        program.emit(f'print({name}({", ".join(["1"] * (arity + 1))}));', None)
        return f'line {line}: TypeError: wrong number of arguments: expected {arity}, got {arity + 1}'
    if kind == 'not':
        program.emit(f'print(not {some_int});', None)
        return f'line {line}: TypeError: operand of not must be bool, got int'
    if kind == 'compare':
        program.emit(f'print({some_int} < "a");', None)
        return f'line {line}: TypeError: cannot compare int and string'
    if kind == 'method':
        target = rng.choice(lists) if lists else '[]'
        program.emit(f'{target}.append(1);', None)
        return f'line {line}: AttributeError: list has no method append'
    if kind == 'int':
        program.emit('print(int("12x"));', None)
        return f'line {line}: ValueError: invalid integer: "12x"'
    if kind == 'and':
        program.emit(f'print(true and {some_int});', None)
        return f'line {line}: TypeError: operands of and must be bool, got int'
    if kind == 'neg':
        target = rng.choice(strs) if strs else '"s"'
        program.emit(f'print(-{target});', None)
        return f'line {line}: TypeError: cannot negate string'
    if kind == 'iterate':
        program.emit(f'for q in {some_int} {{ print(q); }}', None)
        return f'line {line}: TypeError: cannot iterate over int'
    if kind == 'assign':
        program.emit('missing_name = 3;', None)
        return f'line {line}: NameError: undefined variable missing_name'
    if kind == 'recursion':
        program.emit('fn spiral(n) {', None)
        program.emit('    return spiral(n + 1) + 1;', None)
        program.emit('}', None)
        program.emit('print(spiral(0));', None)
        return f'line {line + 1}: RecursionError: maximum recursion depth exceeded'
    program.emit('fn broken(value) {', None)
    program.emit('    let text = "v";', None)
    program.emit('    return text * 2 + value;', None)
    program.emit('}', None)
    program.emit(f'print(broken({some_int}));', None)
    return f'line {line + 2}: TypeError: cannot add string and int'


def run_python(source: str) -> str:
    namespace: dict = {}
    exec(compile(PRELUDE + source, '<twin>', 'exec'), namespace)
    return ''.join(namespace['OUT'])


def random_program(rng, index):
    program = Program(rng)
    program.helper_functions()
    if rng.random() < 0.7:
        program.closure_setup()
    program.statements(rng.randint(4, 9), 3)
    error = None
    if rng.random() < 0.3:
        error = plant_error(program)
    source = '\n'.join(program.pb) + '\n'
    stdout = run_python('\n'.join(program.py) + '\n')
    expected = {'stdout': stdout, 'stderr': (error + '\n') if error else '', 'exit': 1 if error else 0}
    return {'name': f'random-program-{index:03d}', 'source': source}, expected


# hand-written programs ----------------------------------------------------------------
# (name, source, stdout, stderr); stderr ending in ':' is compared as a prefix (syntax errors)

HAND = [
    ('block-scope-shadowing', '''let x = 1;
{
    let x = 2;
    print(x);
    x = 3;
    print(x);
}
print(x);
if true { let x = "inner"; print(x); }
print(x);
''', '2\n3\n1\ninner\n1\n', ''),
    ('closure-captures-variable-not-value', '''fn make() {
    let n = 1;
    let get = fn() { return n; };
    n = 5;
    return get;
}
print(make()());
let counter = 0;
fn bump() { counter = counter + 1; return counter; }
bump(); bump();
print(counter, bump());
''', '5\n2 3\n', ''),
    ('counters-are-independent', '''fn make_counter() {
    let count = 0;
    return fn() { count = count + 1; return count; };
}
let a = make_counter();
let b = make_counter();
a(); a(); b();
print(a(), b(), a());
''', '3 2 4\n', ''),
    ('for-loop-fresh-binding-per-iteration', '''let fs = [];
for i in [10, 20, 30] {
    fs.push(fn() { return i; });
}
print(fs[0](), fs[1](), fs[2]());
let gs = [];
let j = 0;
while j < 3 {
    let k = j;
    gs.push(fn() { return k + j; });
    j = j + 1;
}
print(gs[0](), gs[2]());
''', '10 20 30\n3 5\n', ''),
    ('lookup-at-access-time', '''let a = "global";
{
    fn show() { print(a); }
    show();
    let a = "block";
    show();
}
fn later() { return b * 2; }
let b = 21;
print(later());
''', 'global\nblock\n42\n', ''),
    ('function-params-share-body-scope', '''fn f(x) {
    let x = 2;
    return x;
}
print(f(1));
''', '', 'line 2: NameError: x is already declared\n'),
    ('redeclare-in-same-scope', '''let a = 1;
print(a);
let a = 2;
''', '1\n', 'line 3: NameError: a is already declared\n'),
    ('recursion-depth-999-ok-1000-fails', '''fn depth(n) {
    if n == 0 { return 0; }
    return 1 + depth(n - 1);
}
print(depth(999));
print(depth(1000));
''', '999\n', 'line 3: RecursionError: maximum recursion depth exceeded\n'),
    ('mutual-recursion', '''fn is_even(n) { if n == 0 { return true; } return is_odd(n - 1); }
fn is_odd(n) { if n == 0 { return false; } return is_even(n - 1); }
print(is_even(10), is_odd(7), is_even(997));
''', 'true true false\n', ''),
    ('big-integers', '''let f = 1;
for k in range(1, 3001) { f = f * k; }
let s = str(f);
print(len(s), s[0:10], s[-5:]);
print(2 * 170141183460469231731687303715884105727 + 1);
print(-(10 * 10 * 10 * 10 * 10 * 10 * 10 * 10 * 10 * 10 * 10 * 10 * 10 * 10 * 10 * 10 * 10 * 10 * 10 * 10) / 7);
''', None, ''),
    ('print-huge-integer-digits', '''let x = 1;
for i in range(5000) { x = x * 10; }
x = x + 7;
let text = str(x);
print(len(text), text[-3:], x % 1000);
print(x / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 > 0);
print(x);
''', None, ''),
    ('floor-division-and-modulo', '''print(7 / 2, -7 / 2, 7 / -2, -7 / -2);
print(7 % 3, -7 % 3, 7 % -3, -7 % -3, 0 % 5);
print(-1 / 1000000000000000000000, 10000000000000000000001 % 7);
''', '3 -4 -4 3\n1 2 -2 -1 0\n-1 5\n', ''),
    ('precedence', '''print(1 + 2 * 3, (1 + 2) * 3, -2 * 3, 2 - -3, 10 - 4 - 3, 20 / 4 / 2, 7 - 2 * 3 % 4);
print(not 1 < 2, not false and false, true or false and false, 1 + 1 == 2 and "a" < "b");
''', '7 9 -6 5 3 2 5\nfalse false true true\n', ''),
    ('short-circuit-skips-right-side', '''print(false and missing_name, true or 1 / 0 == 0);
let calls = [];
fn note(v) { calls.push(v); return v; }
print(note(false) and note(true), note(true) or note(false), calls);
''', 'false true\nfalse true [false, true]\n', ''),
    ('strings-index-slice', '''let s = "pebble";
print(s[0], s[-1], s[-6], s[1:3], s[:2], s[4:], s[-3:-1], s[3:1], s[-100:2], s[2:100], s[:]);
print(len(""), "ab" * 3, "x" * 0, "x" * -2, "a" + "b" == "ab", "B" < "a", "abc" < "abd", "ab" < "abc");
''', 'p e p eb pe le bl  pe bble pebble\n0 ababab   true true true true\n', ''),
    ('string-methods', '''let s = "  Hello, World  ";
print(s.trim(), s.upper(), s.lower().trim(), s.find("o"), s.find("xyz"));
print("a,b,,c".split(","), "one".split(","), "a--b".replace("-", "+"), "abc".starts_with("ab"),
      "abc".ends_with("bc"), "abc".contains("d"));
print(["x", "y", "z"].join("-"), [].join(","), "tab\\there".split("\\t"));
''', 'Hello, World   HELLO, WORLD   hello, world 6 -1\n["a", "b", "", "c"] ["one"] a++b true true false\n'
     'x-y-z  ["tab", "here"]\n', ''),
    ('list-methods-and-aliasing', '''let a = [3, 1, 2];
let b = a;
b.push(10);
print(a, len(a));
a.sort();
print(b, b.pop(), b);
let c = a.copy();
c.reverse();
print(a, c, c.contains(3), c.index_of(3), c.index_of(99));
a.insert(0, 7);
a.insert(-1, 8);
a.insert(100, 9);
print(a, a + [0], a == [7, 1, 2, 8, 3, 9], [1, [2]] == [1, [2]], [1] * 3);
let words = ["pear", "Apple", "fig"];
words.sort();
print(words);
''', '[3, 1, 2, 10] 4\n[1, 2, 3] 10 [1, 2, 3]\n[1, 2, 3] [3, 2, 1] true 0 -1\n'
     '[7, 1, 2, 8, 3, 9] [7, 1, 2, 8, 3, 9, 0] true true [1, 1, 1]\n["Apple", "fig", "pear"]\n', ''),
    ('maps-keep-insertion-order', '''let m = {"b": 1, "a": 2, 3: "three"};
m["c"] = 4;
m["b"] = 5;
print(m, len(m), m.keys(), m.values());
print(m.remove("b"), m);
m["b"] = 6;
print(m, m.has("a"), m.has("zz"), m.get("zz", 0), m[3]);
for k in m { print(k, m[k]); }
print({"x": 1, "y": 2} == {"y": 2, "x": 1}, {} == {}, {1: 2, 1: 3});
''', '{"b": 5, "a": 2, 3: "three", "c": 4} 4 ["b", "a", 3, "c"] [5, 2, "three", 4]\n'
     '5 {"a": 2, 3: "three", "c": 4}\n{"a": 2, 3: "three", "c": 4, "b": 6} true false 0 three\n'
     'a 2\n3 three\nc 4\nb 6\ntrue true {1: 3}\n', ''),
    ('for-iterates-snapshot', '''let xs = [1, 2, 3];
for x in xs { xs.push(x * 10); }
print(xs);
let m = {"a": 1};
for k in m { m[k + k] = 2; }
print(m);
for ch in "abc" { print(ch); }
for i in range(5, 0, -2) { print(i); }
''', '[1, 2, 3, 10, 20, 30]\n{"a": 1, "aa": 2}\na\nb\nc\n5\n3\n1\n', ''),
    ('break-continue-nested', '''let out = [];
for i in range(5) {
    if i == 1 { continue; }
    for j in range(5) {
        if j > i { break; }
        if j == 2 { continue; }
        out.push(i * 10 + j);
    }
    if i == 3 { break; }
}
print(out);
let n = 0;
while true { n = n + 1; if n >= 4 { break; } }
print(n);
''', '[0, 20, 21, 30, 31, 33]\n4\n', ''),
    ('return-from-inside-loops', '''fn first_over(xs, limit) {
    for x in xs {
        while true {
            if x > limit { return x; }
            break;
        }
    }
    return nil;
}
print(first_over([1, 5, 9, 12], 6), first_over([1], 6));
fn nothing() { return; }
fn falls_off() { let z = 1; }
print(nothing(), falls_off());
''', '9 nil\nnil nil\n', ''),
    ('value-printing', '''fn named() { return 1; }
print(named, fn(x) { return x; }, print, len, nil, true, false);
print([nil, true, "q\\"uote", "back\\\\slash", "line\\nbreak", "t\\tab", [], {}], "raw\\"text");
print(str([1, "a"]) + "!", str(nil), str(-5), type(1), type("s"), type(true), type(nil), type([]), type({}),
      type(print), type(named));
print();
print("multi", "args", 1, [2]);
''', '<fn named> <fn> <builtin print> <builtin len> nil true false\n'
     '[nil, true, "q\\"uote", "back\\\\slash", "line\\nbreak", "t\\tab", [], {}] raw"text\n'
     '[1, "a"]! nil -5 int string bool nil list map function function\n\nmulti args 1 [2]\n', ''),
    ('equality-is-type-strict', '''print(1 == true, 0 == false, nil == false, "1" == 1, [1] == [true], nil == nil, [] == {});
let f = fn() { return 1; };
let g = f;
print(f == g, f == fn() { return 1; }, print == print);
''', 'false false false false false true false\ntrue false true\n', ''),
    ('builtins-int-and-range', '''print(int("42"), int("-17"), int("007"), int(5), range(3), range(2, 5), range(5, 2), range(0, 10, 4));
print(int(" 1"));
''', '42 -17 7 5 [0, 1, 2] [2, 3, 4] [] [0, 4, 8]\n', 'line 2: ValueError: invalid integer: " 1"\n'),
    ('int-rejects-plus-sign', 'print(int("+1"));\n', '', 'line 1: ValueError: invalid integer: "+1"\n'),
    ('range-step-zero', 'let r = range(1, 5, 0);\n', '', 'line 1: ValueError: range() step must not be zero\n'),
    ('len-of-int', 'print(len([1]), len({}), len("ab"));\nprint(len(5));\n', '1 0 2\n',
     'line 2: TypeError: len() argument must be string, list or map, got int\n'),
    ('builtin-arity', 'print(range());\n', '', 'line 1: TypeError: wrong number of arguments: expected 1 to 3, got 0\n'),
    ('function-arity', 'fn two(a, b) { return a + b; }\nprint(two(1, 2));\nprint(two(1));\n', '3\n',
     'line 3: TypeError: wrong number of arguments: expected 2, got 1\n'),
    ('method-arity-and-unknown', 'let xs = [1];\nprint(xs.contains(1));\nxs.push(1, 2);\n', 'true\n',
     'line 3: TypeError: wrong number of arguments: expected 1, got 2\n'),
    ('method-on-int', 'let n = 4;\nprint(n.upper());\n', '', 'line 2: AttributeError: int has no method upper\n'),
    ('sort-mixed-list', 'let xs = [2, "a", 1];\nxs.sort();\n', '',
     'line 2: TypeError: sort() requires all ints or all strings\n'),
    ('join-non-strings', 'print(["a", 1].join(","));\n', '', 'line 1: TypeError: join() requires a list of strings\n'),
    ('split-argument-type', 'print("a b".split(1));\n', '', 'line 1: TypeError: split() argument must be string, got int\n'),
    ('split-empty-separator', 'print("a b".split(""));\n', '', 'line 1: ValueError: split() separator must not be empty\n'),
    ('pop-empty-list', 'let xs = [];\nxs.push(1);\nprint(xs.pop());\nprint(xs.pop());\n', '1\n',
     'line 4: IndexError: pop from empty list\n'),
    ('map-key-type', 'let m = {};\nm[1] = "one";\nm[true] = 2;\n', '', 'line 3: TypeError: invalid map key type: bool\n'),
    ('map-literal-key-line', 'let m = {\n    "a": 1,\n    [2]: 3\n};\n', '',
     'line 3: TypeError: invalid map key type: list\n'),
    ('map-missing-int-key', 'let m = {1: 2};\nprint(m[1]);\nprint(m[2]);\n', '2\n', 'line 3: KeyError: 2\n'),
    ('map-remove-missing', 'let m = {"a": 1};\nm.remove("b");\n', '', 'line 2: KeyError: "b"\n'),
    ('string-item-assignment', 'let s = "abc";\ns[0] = "x";\n', '',
     'line 2: TypeError: string does not support item assignment\n'),
    ('index-type-errors', 'let xs = [1, 2];\nprint(xs[-2]);\nprint(xs["0"]);\n', '1\n',
     'line 3: TypeError: list indices must be int, got string\n'),
    ('index-not-indexable', 'let n = 5;\nprint(n[0]);\n', '', 'line 2: TypeError: int is not indexable\n'),
    ('list-assign-out-of-range', 'let xs = [1, 2];\nxs[-2] = 5;\nprint(xs);\nxs[2] = 9;\n', '[5, 2]\n',
     'line 4: IndexError: list index out of range\n'),
    ('slice-bound-type', 'print("abc"[1:"2"]);\n', '', 'line 1: TypeError: slice bounds must be int, got string\n'),
    ('call-non-function', 'let x = nil;\nx();\n', '', 'line 2: TypeError: nil is not callable\n'),
    ('or-right-operand-type', 'print(false or false);\nprint(false or 0);\n', 'false\n',
     'line 2: TypeError: operands of or must be bool, got int\n'),
    ('while-condition-type', 'let i = 3;\nwhile i {\n    i = i - 1;\n}\n', '', 'line 2: TypeError: condition must be bool, got int\n'),
    ('elif-condition-line', 'let v = "s";\nif false {\n    print(1);\n} elif v {\n    print(2);\n}\n', '',
     'line 4: TypeError: condition must be bool, got string\n'),
    ('error-line-of-operator-in-multiline-expression', '''let total = 1 *
    2 -
    "three";
''', '', 'line 2: TypeError: cannot subtract int and string\n'),
    ('error-line-of-call-paren', '''fn f(a) { return a; }
let r = f
(
    1, 2);
''', '', 'line 3: TypeError: wrong number of arguments: expected 1, got 2\n'),
    ('error-line-inside-called-function', '''fn inner(x) {
    let y = x + 1;
    return y / 0;
}
fn outer(x) {
    return inner(x) + 1;
}
print("before");
print(outer(1));
print("after");
''', 'before\n', 'line 3: ZeroDivisionError: division by zero\n'),
    ('error-line-of-index-bracket', '''let xs = [1, 2, 3];
print(xs
    [5]);
''', '', 'line 3: IndexError: list index out of range\n'),
    ('error-line-of-name', '''let a = 1;
print(a +
    b);
''', '', 'line 3: NameError: undefined variable b\n'),
    ('error-line-of-method-name', '''let s = "x";
print(s.
    shout());
''', '', 'line 3: AttributeError: string has no method shout\n'),
    ('output-before-error-is-kept', 'print(1);\nprint(2);\nlet x = [1][3];\nprint(3);\n', '1\n2\n',
     'line 3: IndexError: list index out of range\n'),
    ('evaluation-order-left-to-right', '''let log = [];
fn t(v) { log.push(v); return v; }
let m = {t("k1"): t(1), t("k2"): t(2)};
print(t(1) + t(2) * t(3), [t(4), t(5)], log);
fn f(a, b) { return a - b; }
print(t(f)(t(10), t(3)), len(log));
''', '7 [4, 5] ["k1", 1, "k2", 2, 1, 2, 3, 4, 5]\n7 12\n', ''),
    ('assignment-evaluates-value-first', '''let xs = [0, 0];
fn side() { print("side"); return 1; }
xs[side()] = side() + 1;
print(xs);
undefined_var = side();
''', 'side\nside\n[0, 2]\nside\n', 'line 5: NameError: undefined variable undefined_var\n'),
    ('first-class-functions', '''fn compose(f, g) { return fn(x) { return f(g(x)); }; }
fn inc(x) { return x + 1; }
let double = fn(x) { return x * 2; };
let h = compose(inc, double);
print(h(5), compose(double, inc)(5), compose(h, h)(1));
let table = {"inc": inc, "double": double};
print(table["double"](table["inc"](3)));
fn apply_n(f, n, x) { while n > 0 { x = f(x); n = n - 1; } return x; }
print(apply_n(double, 10, 1));
''', '11 12 7\n8\n1024\n', ''),
    ('builtins-can-be-shadowed', '''let len = fn(x) { return 42; };
print(len([1, 2]));
{
    let print = 5;
}
print("still works");
''', '42\nstill works\n', ''),
    ('comments-and-semicolons', '''# a comment line
let a = 1; let b = 2; # trailing comment
print(a + b); print("# not a comment");
''', '3\n# not a comment\n', ''),
]

SYNTAX = [
    ('syntax-missing-semicolon', 'let a = 1\nprint(a);\n', 'line 2: SyntaxError:'),
    ('syntax-chained-comparison', 'print(1 < 2 < 3);\n', 'line 1: SyntaxError:'),
    ('syntax-break-outside-loop', 'let x = 1;\nif true {\n    break;\n}\n', 'line 3: SyntaxError:'),
    ('syntax-break-inside-function-inside-loop', 'for i in [1] {\n    let f = fn() {\n        continue;\n    };\n}\n',
     'line 3: SyntaxError:'),
    ('syntax-return-outside-function', 'print(1);\nreturn 2;\n', 'line 2: SyntaxError:'),
    ('syntax-invalid-assignment-target', 'let a = 1;\na + 1 = 2;\n', 'line 2: SyntaxError:'),
    ('syntax-unterminated-string', 'print(1);\nprint("abc);\n', 'line 2: SyntaxError:'),
    ('syntax-invalid-escape', 'print("a\\qb");\n', 'line 1: SyntaxError:'),
    ('syntax-unexpected-end', 'fn f() {\n    return 1;\n', 'line 2: SyntaxError:'),
    ('syntax-duplicate-parameter', 'fn f(a,\n  a) { return a; }\n', 'line 2: SyntaxError:'),
    ('syntax-property-access-without-call', 'let s = "a";\nprint(s.upper);\n', 'line 2: SyntaxError:'),
    ('syntax-error-prevents-any-output', 'print("never");\nlet = 3;\n', 'line 2: SyntaxError:'),
    ('syntax-bad-character', 'let a = 1;\nlet b = a ! 2;\n', 'line 2: SyntaxError:'),
]

PERFORMANCE = [
    ('performance-while-loop-million', '''let i = 0;
let total = 0;
while i < 1000000 {
    total = total + i * i % 7;
    i = i + 1;
}
print(total);
''', '''i = 0
total = 0
while i < 1000000:
    total = total + i * i % 7
    i = i + 1
pb_print(total)
'''),
    ('performance-nested-for-million', '''let count = 0;
for i in range(1000) {
    for j in range(1000) {
        if (i + j) % 3 == 0 { count = count + 1; }
    }
}
print(count);
''', '''count = 0
for i in range(1000):
    for j in range(1000):
        if (i + j) % 3 == 0: count = count + 1
pb_print(count)
'''),
    ('performance-sieve', '''let limit = 400000;
let flags = [true] * (limit + 1);
flags[0] = false;
flags[1] = false;
let p = 2;
while p * p <= limit {
    if flags[p] {
        let k = p * p;
        while k <= limit { flags[k] = false; k = k + p; }
    }
    p = p + 1;
}
let count = 0;
let last = 0;
for i in range(limit + 1) { if flags[i] { count = count + 1; last = i; } }
print(count, last);
''', '''limit = 400000
flags = [True] * (limit + 1)
flags[0] = False
flags[1] = False
p = 2
while p * p <= limit:
    if flags[p]:
        k = p * p
        while k <= limit:
            flags[k] = False
            k = k + p
    p = p + 1
count = 0
last = 0
for i in range(limit + 1):
    if flags[i]:
        count = count + 1
        last = i
pb_print(count, last)
'''),
    ('performance-function-calls', '''fn step(x, k) { return (x * 31 + k) % 1000003; }
let x = 1;
for k in range(400000) { x = step(x, k); }
print(x);
fn fib(n) { if n < 2 { return n; } return fib(n - 1) + fib(n - 2); }
print(fib(24));
''', '''def step(x, k): return (x * 31 + k) % 1000003
x = 1
for k in range(400000): x = step(x, k)
pb_print(x)
def fib(n):
    if n < 2: return n
    return fib(n - 1) + fib(n - 2)
pb_print(fib(24))
'''),
    ('performance-maps-and-strings', '''let counts = {};
let i = 0;
while i < 300000 {
    let key = "k" + str(i % 97);
    counts[key] = counts.get(key, 0) + 1;
    i = i + 1;
}
let parts = [];
for k in counts.keys() { if counts[k] > 3093 { parts.push(k); } }
print(len(counts), parts.join(","));
''', '''counts = {}
i = 0
while i < 300000:
    key = "k" + str(i % 97)
    counts[key] = counts.get(key, 0) + 1
    i = i + 1
parts = []
for k in list(counts.keys()):
    if counts[k] > 3093: parts.append(k)
pb_print(len(counts), ",".join(parts))
'''),
    ('performance-closure-calls', '''fn make_acc() {
    let total = 0;
    return fn(v) { total = total + v; return total; };
}
let acc = make_acc();
let last = 0;
for v in range(500000) { last = acc(v % 10); }
print(last);
''', '''def make_acc():
    total = 0
    def inner(v):
        nonlocal total
        total = total + v
        return total
    return inner
acc = make_acc()
last = 0
for v in range(500000): last = acc(v % 10)
pb_print(last)
'''),
]


def _big_integers():
    f = 1
    for k in range(1, 3001):
        f *= k
    s = str(f)
    return f'{len(s)} {s[0:10]} {s[-5:]}\n{2 * 170141183460469231731687303715884105727 + 1}\n{-(10 ** 20) // 7}\n'


def _huge_digits():
    x = 10 ** 5000 + 7
    return f'{len(str(x))} {str(x)[-3:]} {x % 1000}\n{"true" if x // 10 ** 80 > 0 else "false"}\n{x}\n'


def hand_cases():
    cases, expected = [], {}
    for name, source, stdout, stderr in HAND:
        if stdout is None:
            stdout = {'big-integers': _big_integers, 'print-huge-integer-digits': _huge_digits}[name]()
        cases.append({'name': name, 'source': source})
        expected[name] = {'stdout': stdout, 'stderr': stderr, 'exit': 1 if stderr else 0}
    for name, source, prefix in SYNTAX:
        cases.append({'name': name, 'source': source})
        expected[name] = {'stdout': '', 'stderr': prefix, 'exit': 1, 'prefix': True}
    for name, source, twin in PERFORMANCE:
        cases.append({'name': name, 'source': source, 'timed': True})
        expected[name] = {'stdout': run_python(twin), 'stderr': '', 'exit': 0}
    return cases, expected


def build(rng):
    cases, expected = hand_cases()
    for index in range(130):
        case, result = random_program(rng, index)
        cases.append(case)
        expected[case['name']] = result
    return cases, expected, {}


def compare(case, observation, expected):
    if not isinstance(observation, dict):
        return 'malformed: observation is not an object'
    if observation.get('timeout'):
        if 'cpu_seconds' in observation:
            return (f'too slow: used {observation["cpu_seconds"]} s of CPU time, budget '
                    f'{observation.get("cpu_budget")} s')
        return 'timeout: the program did not finish within the time limit'
    if observation.get('exit') != expected['exit']:
        return f'exit status: got {observation.get("exit")!r}'
    if observation.get('stdout') != expected['stdout']:
        return 'stdout: printed output differs'
    stderr = observation.get('stderr')
    if not isinstance(stderr, str):
        return 'malformed: stderr missing'
    if expected.get('prefix'):
        if not stderr.startswith(expected['stderr']) or stderr.count('\n') != 1 or not stderr.endswith('\n'):
            return f'syntax error report: got {stderr[:120]!r}'
    elif stderr != expected['stderr']:
        return f'error report: got {stderr[:160]!r}'
    return None
