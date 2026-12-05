"""Hidden check for spreadsheet-engine.

Expected values come from an independent naive oracle in this file: it keeps only the input texts, and for
every observation re-parses every formula (regex tokenizer, precedence-climbing parser), finds cycle cells with
Kosaraju's algorithm and evaluates the whole sheet from scratch by memoised recursion. Pure-arithmetic formulas
are additionally cross-checked against Python's own evaluation of a fully parenthesised twin expression.
"""
from __future__ import annotations

import decimal
import math
import re
import sys
import threading

MAX_ROW, MAX_COL = 10000, 702

# ----------------------------------------------------------------------------------------------------------
# oracle: addresses and formatting
# ----------------------------------------------------------------------------------------------------------


def col_index(letters):
    index = 0
    for ch in letters.upper():
        index = index * 26 + ord(ch) - 64
    return index


def col_letters(index):
    out = ''
    while index:
        index, rest = divmod(index - 1, 26)
        out = chr(65 + rest) + out
    return out


def addr(row, col):
    return col_letters(col) + str(row)


def parse_addr(text):
    match = re.fullmatch(r'([A-Za-z]{1,2})([1-9][0-9]*)', text)
    row, col = int(match.group(2)), col_index(match.group(1))
    assert row <= MAX_ROW and col <= MAX_COL
    return row, col


def show_number(x):
    if x == math.floor(x) and abs(x) < 1e15:
        return '%d' % x
    return '%.15g' % x


# oracle values: ('n', float) ('s', str) ('b', bool) ('e', code) and EMPTY
EMPTY = ('empty',)
E_DIV, E_VAL, E_REF, E_NAME, E_CYC = (('e', '#DIV/0!'), ('e', '#VALUE!'), ('e', '#REF!'), ('e', '#NAME?'),
                                      ('e', '#CYCLE!'))


def text_of(v):
    if v is EMPTY:
        return ''
    if v[0] == 'n':
        return show_number(v[1])
    if v[0] == 'b':
        return 'TRUE' if v[1] else 'FALSE'
    return v[1]


# ----------------------------------------------------------------------------------------------------------
# oracle: tokens and parser
# ----------------------------------------------------------------------------------------------------------

REF_RE = r'(\$?)([A-Za-z]{1,2})(\$?)([1-9][0-9]*)(?![A-Za-z0-9_($.])'
TOKEN_RE = re.compile(r'''
    (?P<space>[ \t]+)
  | (?P<number>[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?(?![0-9.eE]))
  | (?P<string>"(?:[^"]|"")*")
  | (?P<referr>\#REF!)
  | (?P<range>''' + REF_RE + ':' + REF_RE + r''')
  | (?P<ref>''' + REF_RE + r''')
  | (?P<word>[A-Za-z][A-Za-z0-9_.]*)
  | (?P<op><>|<=|>=|[-+*/^&=<>(),])
''', re.X)


class Bad(Exception):
    pass


def ref_tuple(groups):
    dollar_col, letters, dollar_row, digits = groups
    return [int(digits), col_index(letters), dollar_row == '$', dollar_col == '$']


def in_sheet(ref):
    return 1 <= ref[0] <= MAX_ROW and 1 <= ref[1] <= MAX_COL


def lex(body):
    """[(kind, value, start, end)]; raises Bad on a syntax error."""
    out = []
    pos = 0
    while pos < len(body):
        m = TOKEN_RE.match(body, pos)
        if not m:
            raise Bad('lex')
        kind = m.lastgroup
        start, end = m.span()
        if kind == 'range':
            # numbered groups: space, number, string, referr, range, 4 + 4 ref parts, ref, 4 ref parts, ...
            first = ref_tuple(m.group(6, 7, 8, 9))
            second = ref_tuple(m.group(10, 11, 12, 13))
            if not (in_sheet(first) and in_sheet(second)):
                raise Bad('range out of sheet')
            out.append(('range', (first, second), start, end))
        elif kind == 'ref':
            ref = ref_tuple(m.group(15, 16, 17, 18))
            if in_sheet(ref):
                out.append(('ref', ref, start, end))
            else:
                if body[start] == '$':
                    raise Bad('ref out of sheet')
                word = re.compile(r'[A-Za-z][A-Za-z0-9_.]*').match(body, start)
                out.append(('word', word.group(), start, word.end()))
                end = word.end()
        elif kind == 'number':
            out.append(('number', float(m.group()), start, end))
        elif kind == 'string':
            out.append(('string', m.group()[1:-1].replace('""', '"'), start, end))
        elif kind == 'referr':
            out.append(('referr', None, start, end))
        elif kind == 'word':
            w = m.group()
            if body[end:end + 1] == ':':
                raise Bad('bad range')
            out.append(('word', w, start, end))
        elif kind == 'op':
            out.append(('op', m.group(), start, end))
        pos = end
    return out


BINARY = {'=': 1, '<>': 1, '<': 1, '<=': 1, '>': 1, '>=': 1, '&': 2, '+': 3, '-': 3, '*': 4, '/': 4, '^': 5}


def parse_formula(body):
    """Tree of tuples, or raises Bad."""
    toks = lex(body)
    toks.append(('end', None, len(body), len(body)))
    state = [0]

    def peek():
        return toks[state[0]]

    def advance():
        state[0] += 1
        return toks[state[0] - 1]

    def expect_op(op):
        t = advance()
        if t[0] != 'op' or t[1] != op:
            raise Bad('expected ' + op)

    def expr(min_level):
        left = prefix()
        while True:
            t = peek()
            if t[0] != 'op' or t[1] not in BINARY:
                return left
            level = BINARY[t[1]]
            if level < min_level:
                return left
            advance()
            if t[1] == '^':
                right = expr(5)  # right associative
            else:
                right = expr(level + 1)
            left = ('bin', t[1], left, right)

    def prefix():
        t = peek()
        if t[0] == 'op' and t[1] in '+-' and len(t[1]) == 1:
            advance()
            return ('neg' if t[1] == '-' else 'pos', prefix())
        return atom()

    def atom():
        t = advance()
        kind = t[0]
        if kind == 'number':
            return ('lit', ('n', t[1]))
        if kind == 'string':
            return ('lit', ('s', t[1]))
        if kind == 'ref':
            return ('ref', t[1])
        if kind == 'range':
            return ('range', t[1])
        if kind == 'referr':
            return ('lit', E_REF)
        if kind == 'word':
            if peek()[0] == 'op' and peek()[1] == '(':
                advance()
                args = []
                if not (peek()[0] == 'op' and peek()[1] == ')'):
                    args.append(expr(1))
                    while peek()[0] == 'op' and peek()[1] == ',':
                        advance()
                        args.append(expr(1))
                expect_op(')')
                return ('call', t[1].upper(), args)
            if t[1].upper() in ('TRUE', 'FALSE'):
                return ('lit', ('b', t[1].upper() == 'TRUE'))
            return ('lit', E_NAME)
        if kind == 'op' and t[1] == '(':
            inner = expr(1)
            expect_op(')')
            return ('paren', inner)
        raise Bad('unexpected')

    tree = expr(1)
    if peek()[0] != 'end':
        raise Bad('trailing')
    return tree


def static_refs(tree, out):
    tag = tree[0]
    if tag == 'ref':
        out.add((tree[1][0], tree[1][1]))
    elif tag == 'range':
        (r1, c1, *_), (r2, c2, *_) = tree[1]
        for r in range(min(r1, r2), max(r1, r2) + 1):
            for c in range(min(c1, c2), max(c1, c2) + 1):
                out.add((r, c))
    elif tag in ('neg', 'pos', 'paren'):
        static_refs(tree[1], out)
    elif tag == 'bin':
        static_refs(tree[2], out)
        static_refs(tree[3], out)
    elif tag == 'call':
        for arg in tree[2]:
            static_refs(arg, out)
    return out


# ----------------------------------------------------------------------------------------------------------
# oracle: evaluation of the whole sheet from scratch
# ----------------------------------------------------------------------------------------------------------

NUMBER_TEXT = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')


def ok_number(x):
    return ('n', x) if math.isfinite(x) else E_VAL


def as_num(v):
    if v is EMPTY:
        return 0.0
    if v[0] == 'n':
        return v[1]
    if v[0] == 'b':
        return float(v[1])
    if v[0] == 'e':
        return v
    return E_VAL


def as_flag(v):
    if v is EMPTY:
        return False
    if v[0] == 'b':
        return v[1]
    if v[0] == 'n':
        return v[1] != 0
    if v[0] == 'e':
        return v
    return E_VAL


def is_err(v):
    return isinstance(v, tuple) and v[:1] == ('e',)


def order_of(a, b):
    rank = {'n': 0, 's': 1, 'b': 2}
    if a is EMPTY and b is EMPTY:
        return 0
    if a is EMPTY:
        a = {'n': ('n', 0.0), 's': ('s', ''), 'b': ('b', False)}[b[0]]
    if b is EMPTY:
        b = {'n': ('n', 0.0), 's': ('s', ''), 'b': ('b', False)}[a[0]]
    if a[0] != b[0]:
        return (rank[a[0]] > rank[b[0]]) - (rank[a[0]] < rank[b[0]])
    x, y = a[1], b[1]
    if a[0] == 's':
        x, y = x.lower(), y.lower()
    return (x > y) - (x < y)


def round_away(x, d):
    places = int(d)
    shift = decimal.Decimal(repr(x)).scaleb(places)
    whole = shift.to_integral_value(rounding=decimal.ROUND_HALF_UP)
    return float(whole.scaleb(-places))


class Model:
    """Input texts only; everything else is recomputed from scratch on demand."""

    def __init__(self):
        self.cells = {}

    # edits ---------------------------------------------------------------------------------------------
    def set(self, a, text):
        pos = parse_addr(a)
        if text == '':
            self.cells.pop(pos, None)
        else:
            self.cells[pos] = text

    def rewrite(self, text, fix):
        if not text.startswith('='):
            return text
        body = text[1:]
        try:
            parse_formula(body)
            toks = lex(body)
        except Bad:
            return text
        pieces, last = [], 0
        for kind, value, start, end in toks:
            if kind in ('ref', 'range'):
                pieces.append(body[last:start])
                pieces.append(fix(kind, value))
                last = end
        pieces.append(body[last:])
        return '=' + ''.join(pieces)

    @staticmethod
    def emit(ref):
        row, col, abs_row, abs_col = ref
        return ('$' if abs_col else '') + col_letters(col) + ('$' if abs_row else '') + str(row)

    def copy(self, source, target):
        (sr, sc), (tr, tc) = parse_addr(source), parse_addr(target)
        text = self.cells.get((sr, sc), '')

        def moved(ref):
            row = ref[0] if ref[2] else ref[0] + tr - sr
            col = ref[1] if ref[3] else ref[1] + tc - sc
            return [row, col, ref[2], ref[3]]

        def fix(kind, value):
            if kind == 'ref':
                new = moved(value)
                return self.emit(new) if in_sheet(new) else '#REF!'
            a, b = moved(value[0]), moved(value[1])
            if in_sheet(a) and in_sheet(b):
                return self.emit(a) + ':' + self.emit(b)
            return '#REF!'

        self.set(target, self.rewrite(text, fix))

    def structure(self, op, where, count):
        rows = op.endswith('rows')
        insert = op.startswith('insert')
        first = where if rows else col_index(where)
        k = 0 if rows else 1

        limit = MAX_ROW if rows else MAX_COL

        def new_index(i):
            if insert:
                i = i + count if i >= first else i
                return i if i <= limit else None
            if i < first:
                return i
            if i < first + count:
                return None
            return i - count

        def fix(kind, value):
            if kind == 'ref':
                n = new_index(value[k])
                if n is None:
                    return '#REF!'
                ref = list(value)
                ref[k] = n
                return self.emit(ref)
            a, b = list(value[0]), list(value[1])
            if insert:
                if new_index(a[k]) is None or new_index(b[k]) is None:
                    return '#REF!'
                a[k], b[k] = new_index(a[k]), new_index(b[k])
                return self.emit(a) + ':' + self.emit(b)
            lo, hi = sorted((a[k], b[k]))
            kept = [i for i in range(lo, hi + 1) if new_index(i) is not None]
            if not kept:
                return '#REF!'
            new_lo, new_hi = new_index(kept[0]), new_index(kept[-1])
            if a[k] <= b[k]:
                a[k], b[k] = new_lo, new_hi
            else:
                a[k], b[k] = new_hi, new_lo
            return self.emit(a) + ':' + self.emit(b)

        if insert and any(new_index(pos[k]) is None for pos in self.cells):
            return 'ValueError'
        cells = {}
        for pos, text in self.cells.items():
            n = new_index(pos[k])
            if n is None:
                continue
            new_pos = (n, pos[1]) if rows else (pos[0], n)
            cells[new_pos] = self.rewrite(text, fix)
        self.cells = cells

    # evaluation ----------------------------------------------------------------------------------------
    def solve(self):
        trees, graph = {}, {}
        for pos, text in self.cells.items():
            if text.startswith('='):
                try:
                    trees[pos] = parse_formula(text[1:])
                except Bad:
                    trees[pos] = None
                graph[pos] = static_refs(trees[pos], set()) if trees[pos] is not None else set()
        cyclic = self.cycle_cells(graph)
        memo = {}

        def value(pos):
            if pos in memo:
                return memo[pos]
            text = self.cells.get(pos)
            if text is None:
                result = EMPTY
            elif pos in cyclic:
                result = E_CYC
            elif pos in trees:
                tree = trees[pos]
                result = E_NAME if tree is None else calc(tree)
                if result is EMPTY:
                    result = ('n', 0.0)
            elif NUMBER_TEXT.fullmatch(text) and math.isfinite(float(text)):
                result = ('n', float(text))
            else:
                result = ('s', text)
            memo[pos] = result
            return result

        def cells_of(arg):
            if arg[0] == 'ref':
                return [(value((arg[1][0], arg[1][1])), True)]
            if arg[0] == 'range':
                (r1, c1, *_), (r2, c2, *_) = arg[1]
                return [(value((r, c)), True) for r in range(min(r1, r2), max(r1, r2) + 1)
                        for c in range(min(c1, c2), max(c1, c2) + 1)]
            return [(calc(arg), False)]

        def calc(t):
            tag = t[0]
            if tag == 'lit':
                return t[1]
            if tag == 'ref':
                return value((t[1][0], t[1][1]))
            if tag == 'range':
                return E_VAL
            if tag == 'paren':
                return calc(t[1])
            if tag in ('neg', 'pos'):
                x = as_num(calc(t[1]))
                if is_err(x):
                    return x
                return ('n', -x if tag == 'neg' else x)
            if tag == 'bin':
                return binary(t[1], calc(t[2]), calc(t[3]))
            return function(t[1], t[2])

        def binary(op, a, b):
            if is_err(a):
                return a
            if is_err(b):
                return b
            if op == '&':
                return ('s', text_of(a) + text_of(b))
            if BINARY[op] == 1:
                o = order_of(a, b)
                return ('b', {'=': o == 0, '<>': o != 0, '<': o < 0, '<=': o <= 0, '>': o > 0, '>=': o >= 0}[op])
            x, y = as_num(a), as_num(b)
            if is_err(x):
                return x
            if is_err(y):
                return y
            if op == '/' and y == 0:
                return E_DIV
            if op == '^':
                if x == 0 and y < 0:
                    return E_DIV
                if x < 0 and not float(y).is_integer():
                    return E_VAL
                try:
                    return ok_number(math.pow(x, y))
                except OverflowError:
                    return E_VAL
            return ok_number({'+': lambda: x + y, '-': lambda: x - y, '*': lambda: x * y,
                              '/': lambda: x / y}[op]())

        def function(name, args):
            arity = {'SUM': (1, 99), 'AVERAGE': (1, 99), 'MIN': (1, 99), 'MAX': (1, 99), 'COUNT': (1, 99),
                     'AND': (1, 99), 'OR': (1, 99), 'CONCAT': (1, 99), 'IF': (2, 3), 'NOT': (1, 1),
                     'ROUND': (2, 2), 'LEN': (1, 1)}
            if name not in arity:
                return E_NAME
            if not arity[name][0] <= len(args) <= arity[name][1]:
                return E_VAL
            if name in ('SUM', 'AVERAGE', 'MIN', 'MAX', 'AND', 'OR'):
                found = []
                for arg in args:
                    for v, direct in cells_of(arg):
                        if is_err(v):
                            return v
                        if v is EMPTY:
                            continue
                        if v[0] == 'n' or (v[0] == 'b' and (not direct or name in ('AND', 'OR'))):
                            found.append(float(v[1]) if v[0] == 'n' else v[1])
                        elif not direct:
                            return E_VAL
                if name == 'SUM':
                    total = 0.0
                    for x in found:
                        total += x
                    return ok_number(total)
                if name == 'AVERAGE':
                    if not found:
                        return E_DIV
                    total = 0.0
                    for x in found:
                        total += x
                    return ok_number(total / len(found))
                if name in ('MIN', 'MAX'):
                    if not found:
                        return ('n', 0.0)
                    return ('n', min(found) if name == 'MIN' else max(found))
                if not found:
                    return E_VAL
                flags = [x != 0 if not isinstance(x, bool) else x for x in found]
                return ('b', all(flags) if name == 'AND' else any(flags))
            if name == 'COUNT':
                return ('n', float(sum(1 for arg in args for v, _ in cells_of(arg)
                                       if v is not EMPTY and v[0] == 'n')))
            if name == 'CONCAT':
                out = ''
                for arg in args:
                    for v, _ in cells_of(arg):
                        if is_err(v):
                            return v
                        out += text_of(v)
                return ('s', out)
            if name == 'IF':
                c = as_flag(calc(args[0]))
                if is_err(c):
                    return c
                if c:
                    return calc(args[1])
                return calc(args[2]) if len(args) > 2 else ('b', False)
            if name == 'NOT':
                c = as_flag(calc(args[0]))
                return c if is_err(c) else ('b', not c)
            if name == 'ROUND':
                x, d = as_num(calc(args[0])), as_num(calc(args[1]))
                if is_err(x):
                    return x
                if is_err(d):
                    return d
                return ok_number(round_away(x, d))
            v = calc(args[0])
            return v if is_err(v) else ('n', float(len(text_of(v))))

        return value

    @staticmethod
    def cycle_cells(graph):
        """Cells on a cycle of the static reference graph (Kosaraju, iterative)."""
        order, seen = [], set()
        for root in graph:
            if root in seen:
                continue
            seen.add(root)
            stack = [(root, iter(graph[root]))]
            while stack:
                node, it = stack[-1]
                for nxt in it:
                    if nxt in graph and nxt not in seen:
                        seen.add(nxt)
                        stack.append((nxt, iter(graph[nxt])))
                        break
                else:
                    stack.pop()
                    order.append(node)
        reverse = {node: [] for node in graph}
        for node, targets in graph.items():
            for t in targets:
                if t in graph:
                    reverse[t].append(node)
        assigned, cyclic = set(), set()
        for root in reversed(order):
            if root in assigned:
                continue
            component, stack = [], [root]
            assigned.add(root)
            while stack:
                node = stack.pop()
                component.append(node)
                for nxt in reverse[node]:
                    if nxt not in assigned:
                        assigned.add(nxt)
                        stack.append(nxt)
            if len(component) > 1 or root in graph[root]:
                cyclic.update(component)
        return cyclic

    def observe(self, op):
        kind = op[0]
        if kind == 'snap':
            value = self.solve()
            out = []
            for a in op[1]:
                v = value(parse_addr(a))
                out.append([tag(v), text_of(v)])
            return out
        if kind == 'inputs':
            return [self.cells.get(parse_addr(a), '') for a in op[1]]
        if kind == 'csv':
            if not self.cells:
                return ''
            value = self.solve()
            rows = max(r for r, _ in self.cells)
            cols = max(c for _, c in self.cells)
            lines = []
            for r in range(1, rows + 1):
                fields = []
                for c in range(1, cols + 1):
                    s = text_of(value((r, c)))
                    if re.search(r'[,"\r\n]', s):
                        s = '"' + s.replace('"', '""') + '"'
                    fields.append(s)
                lines.append(','.join(fields) + '\n')
            return ''.join(lines)
        raise AssertionError(kind)

    def apply(self, op):
        kind = op[0]
        if kind == 'set':
            self.set(op[1], op[2])
        elif kind == 'copy':
            self.copy(op[1], op[2])
        elif kind in ('insert_rows', 'delete_rows', 'insert_cols', 'delete_cols'):
            assert self.structure(kind, op[1], op[2]) is None, 'generated insertion pushes cells out'
        elif kind == 'error':
            return op[1]
        else:
            return self.observe(op)
        return None


def tag(v):
    if v is EMPTY:
        return None
    return {'n': 'N', 's': 'T', 'b': 'B', 'e': 'E'}[v[0]], v[1]


OBSERVING = ('snap', 'inputs', 'csv', 'error')


def run_oracle(ops):
    result = {}

    def work():
        try:
            model = Model()
            out = []
            for op in ops:
                r = model.apply(op)
                if op[0] in OBSERVING:
                    out.append(r)
            result['out'] = out
        except BaseException as error:  # noqa: BLE001 - re-raised in the caller
            result['error'] = error

    old = sys.getrecursionlimit()
    sys.setrecursionlimit(200000)
    threading.stack_size(512 * 1024 * 1024)
    try:
        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
    finally:
        threading.stack_size(0)
        sys.setrecursionlimit(old)
    if 'error' in result:
        raise result['error']
    return result['out']


# ----------------------------------------------------------------------------------------------------------
# generators
# ----------------------------------------------------------------------------------------------------------

CMP, CAT, ADD, MUL, POW, UNARY, ATOM = 1, 2, 3, 4, 5, 6, 7
TEXTS = ['apple', 'Apple', 'banana', 'b', '', 'x y', 'TRUE', 'Hello, "world"', '12abc', ' 5', 'zz', 'Zed',
         'line\nbreak', '-', 'FALSE', '1,5', 'café']
NUMBER_INPUTS = ['0', '1', '2', '3', '-1', '7', '10', '2.5', '-0.5', '0.1', '0.2', '1e2', '.5', '5.', '007',
                 '+4', '-3.25', '1E-2', '100', '42', '1.5', '6', '12', '-8']
WEIRD_FORMULAS = ['=1+', '=SUM(A1', '=A1 : A2', '=.5', '="abc', '=1..2', '=', '=)', '=A1 B1', '=(1', '=1,2',
                  '=$1', '=A0', '=#REF', '=1e', '=SUM(,)', '=A1:', '=2**3', '=1 % 2', "='x'"]


class Expr:
    def __init__(self, text, level, py=None):
        self.text, self.level, self.py = text, level, py


def wrap(e, minimum):
    return e.text if e.level >= minimum else '(' + e.text + ')'


def fmt_num(x):
    if x == int(x):
        return str(int(x))
    return repr(x)


class Gen:
    def __init__(self, rng, rows=8, cols=6):
        self.rng, self.rows, self.cols = rng, rows, cols

    def cell(self):
        return self.rng.randint(1, self.rows), self.rng.randint(1, self.cols)

    def ref_text(self, row, col):
        rng = self.rng
        letters = col_letters(col)
        if rng.random() < 0.15:
            letters = letters.lower()
        text = ('$' if rng.random() < 0.15 else '') + letters + ('$' if rng.random() < 0.15 else '') + str(row)
        return text

    def range_text(self):
        r1, c1 = self.cell()
        r2, c2 = self.cell()
        if self.rng.random() < 0.8:
            r1, r2 = sorted((r1, r2))
            c1, c2 = sorted((c1, c2))
        return self.ref_text(r1, c1) + ':' + self.ref_text(r2, c2)

    def literal(self):
        rng = self.rng
        choice = rng.random()
        if choice < 0.6:
            return Expr(fmt_num(rng.choice([0, 1, 2, 3, 4, 5, 7, 10, 12, 0.5, 1.5, 2.5, 0.1, 100])), ATOM)
        if choice < 0.8:
            s = rng.choice(['a', 'B', '', 'apple', 'x"y', 'TRUE', '3'])
            return Expr('"' + s.replace('"', '""') + '"', ATOM)
        return Expr(rng.choice(['TRUE', 'FALSE', 'true']), ATOM)

    def expr(self, depth):
        rng = self.rng
        if depth <= 0 or rng.random() < 0.25:
            if rng.random() < 0.55:
                return Expr(self.ref_text(*self.cell()), ATOM)
            return self.literal()
        roll = rng.random()
        if roll < 0.35:
            op = rng.choice(['+', '-', '*', '/', '+', '*', '^'])
            level = {'+': ADD, '-': ADD, '*': MUL, '/': MUL, '^': POW}[op]
            left = self.expr(depth - 1)
            if op == '^':
                right = Expr(rng.choice(['2', '0', '1', '3', '0.5', '-1']), ATOM)
                return Expr(wrap(left, UNARY) + '^' + wrap(right, POW), POW)
            right = self.expr(depth - 1)
            return Expr(wrap(left, level) + op + wrap(right, level + 1), level)
        if roll < 0.43:
            left, right = self.expr(depth - 1), self.expr(depth - 1)
            return Expr(wrap(left, CAT) + '&' + wrap(right, CAT + 1), CAT)
        if roll < 0.53:
            op = rng.choice(['=', '<>', '<', '<=', '>', '>='])
            left, right = self.expr(depth - 1), self.expr(depth - 1)
            return Expr(wrap(left, CMP) + op + wrap(right, CMP + 1), CMP)
        if roll < 0.58:
            return Expr('-' + wrap(self.expr(depth - 1), UNARY), UNARY)
        if roll < 0.62:
            return Expr('(' + self.expr(depth - 1).text + ')', ATOM)
        return self.call(depth)

    def call(self, depth):
        rng = self.rng
        name = rng.choice(['SUM', 'SUM', 'AVERAGE', 'MIN', 'MAX', 'COUNT', 'IF', 'IF', 'AND', 'OR', 'NOT', 'ROUND',
                           'LEN', 'CONCAT', 'sum', 'If'])
        upper = name.upper()
        if upper in ('SUM', 'AVERAGE', 'MIN', 'MAX', 'COUNT', 'AND', 'OR', 'CONCAT'):
            args = []
            for _ in range(rng.randint(1, 3)):
                r = rng.random()
                if r < 0.45:
                    args.append(self.range_text())
                elif r < 0.7:
                    args.append(self.ref_text(*self.cell()))
                else:
                    args.append(self.expr(depth - 1).text)
        elif upper == 'IF':
            args = [self.expr(depth - 1).text for _ in range(rng.choice([2, 3, 3]))]
        elif upper == 'ROUND':
            args = [self.expr(depth - 1).text, rng.choice(['0', '1', '2', '-1', '1.9', '-0.5', '3'])]
        else:
            args = [self.expr(depth - 1).text]
        if rng.random() < 0.03:  # wrong argument count
            args = args + ['1'] if upper in ('NOT', 'LEN', 'ROUND') else []
        if rng.random() < 0.02:  # unknown function
            name = rng.choice(['SUMM', 'FOO', 'VLOOKUP'])
        if rng.random() < 0.03 and args and upper in ('IF', 'NOT', 'LEN', 'ROUND'):  # range where a value is needed
            args[0] = self.range_text()
        separator = ', ' if rng.random() < 0.3 else ','
        return Expr(name + '(' + separator.join(args) + ')', ATOM)

    def content(self, formula_share=0.45):
        rng = self.rng
        r = rng.random()
        if r < formula_share:
            if rng.random() < 0.04:
                return rng.choice(WEIRD_FORMULAS)
            text = '=' + self.expr(rng.randint(1, 3)).text
            if rng.random() < 0.1:
                text = text.replace('+', ' + ').replace(',', ' , ')
            return text
        if r < formula_share + 0.3:
            return rng.choice(NUMBER_INPUTS)
        return rng.choice(TEXTS)


def all_cells(rows, cols):
    return [addr(r, c) for r in range(1, rows + 1) for c in range(1, cols + 1)]


def random_ops(rng, kind):
    rows, cols = rng.randint(4, 8), rng.randint(3, 6)
    gen = Gen(rng, rows, cols)
    view_rows, view_cols = rows + 3, cols + 2
    view = all_cells(view_rows, view_cols)
    ops = []
    # initial fill
    for r in range(1, rows + 1):
        for c in range(1, cols + 1):
            if rng.random() < 0.7:
                ops.append(['set', addr(r, c), gen.content(0.3 if kind != 'cycles' else 0.6)])
    ops.append(['snap', view])
    steps = rng.randint(10, 25)
    for _ in range(steps):
        roll = rng.random()
        structural = {'structure': 0.35, 'copy': 0.05}.get(kind, 0.07)
        copying = {'copy': 0.35}.get(kind, 0.06)
        if roll < structural:
            op = rng.choice(['insert_rows', 'delete_rows', 'insert_cols', 'delete_cols'])
            count = rng.choice([1, 1, 1, 2, 3])
            if op.endswith('rows'):
                where = rng.randint(1, rows + 1)
            else:
                where = col_letters(rng.randint(1, cols + 1))
                if rng.random() < 0.2:
                    where = where.lower()
            ops.append([op, where, count])
        elif roll < structural + copying:
            ops.append(['copy', addr(*gen.cell()), addr(rng.randint(1, rows + 2), rng.randint(1, cols + 1))])
        elif roll < structural + copying + 0.06:
            ops.append(['set', addr(*gen.cell()), ''])
        else:
            share = {'cycles': 0.85, 'functions': 0.6}.get(kind, 0.5)
            ops.append(['set', addr(*gen.cell()), gen.content(share)])
        if rng.random() < 0.35:
            ops.append(['snap', view])
    ops.append(['inputs', view])
    ops.append(['snap', view])
    ops.append(['csv'])
    return ops


def cycle_ops(rng):
    """Chains and rings of formulas that are closed and broken again."""
    n = rng.randint(3, 9)
    cells = [addr(i + 1, 1) for i in range(n)]
    ops = [['set', 'B1', str(rng.randint(1, 9))]]
    for i in range(n - 1):
        ops.append(['set', cells[i + 1], f'={cells[i]}+1'])
    ops.append(['set', cells[0], '=B1'])
    viewer = ['C1', 'C2', 'C3']
    ops += [['set', 'C1', f'=COUNT(A1:A{n})'], ['set', 'C2', f'=IF(TRUE,1,{cells[-1]})'],
            ['set', 'C3', f'=SUM(A1:A{n})']]
    view = cells + ['B1'] + viewer
    ops.append(['snap', view])
    closer = rng.choice([f'={cells[-1]}', f'=IF(B1>100,{cells[-1]},5)', f'=SUM({cells[-1]})*0',
                         f'=COUNT(A2:A{n})', f'=A1'])
    ops.append(['set', cells[0], closer])
    ops.append(['snap', view])
    mid = rng.randrange(1, n)
    ops.append(['set', cells[mid], str(rng.randint(1, 5))])
    ops.append(['snap', view])
    ops.append(['set', cells[mid], f'={cells[mid - 1]}*2'])
    ops.append(['snap', view])
    ops.append(['set', 'D1', f'=D1+{cells[0]}'])
    ops.append(['set', cells[0], '=7'])
    ops.append(['snap', view + ['D1']])
    ops.append(['delete_rows', rng.randint(1, n), 1])
    ops.append(['snap', view + ['D1']])
    ops.append(['inputs', view + ['D1']])
    return ops


def arith_tree(rng, depth, numeric_cells):
    """(sheet text, level, python text). Only + - * / ^(small integer exponents), unary minus, numbers, refs."""
    if depth == 0 or rng.random() < 0.2:
        if numeric_cells and rng.random() < 0.5:
            a, value = rng.choice(numeric_cells)
            return a, ATOM, '(' + repr(value) + ')'
        x = rng.choice([0, 1, 2, 3, 4, 5, 7, 9, 10, 0.5, 0.25, 1.5, 2.5, 0.1, 0.3, 12, 100])
        return fmt_num(x), ATOM, '(' + repr(float(x)) + ')'
    roll = rng.random()
    if roll < 0.12:
        text, level, py = arith_tree(rng, depth - 1, numeric_cells)
        return '-' + (text if level >= UNARY else '(' + text + ')'), UNARY, '(-' + py + ')'
    if roll < 0.24:
        text, level, py = arith_tree(rng, depth - 1, numeric_cells)
        exponent = rng.choice([0, 1, 2, 3])
        return ((text if level >= UNARY else '(' + text + ')') + '^' + str(exponent), POW,
                '(' + py + '**' + repr(float(exponent)) + ')')
    op = rng.choice(['+', '-', '*', '/'])
    level = ADD if op in '+-' else MUL
    lt, ll, lp = arith_tree(rng, depth - 1, numeric_cells)
    rt, rl, rp = arith_tree(rng, depth - 1, numeric_cells)
    text = (lt if ll >= level else '(' + lt + ')') + op + (rt if rl > level else '(' + rt + ')')
    return text, level, '(' + lp + op + rp + ')'


def arith_ops(rng):
    ops = []
    numeric = []
    for r in range(1, 6):
        text = rng.choice(NUMBER_INPUTS)
        ops.append(['set', addr(r, 1), text])
        numeric.append((addr(r, 1), float(text)))
    checks = []
    for r in range(1, 13):
        text, _, py = arith_tree(rng, rng.randint(2, 4), numeric)
        ops.append(['set', addr(r, 2), '=' + text])
        checks.append((addr(r, 2), py))
    view = [addr(r, 2) for r in range(1, 13)]
    ops.append(['snap', view])
    return ops, checks


def rounding_ops(rng):
    """ROUND on exact and inexact ties at several digit positions."""
    ops = []
    view = []
    for r in range(1, 13):
        digits = rng.choice([0, 0, 1, 2, 3, -1, -2])
        unit = 10.0 ** -digits
        base = rng.randint(-60, 60)
        x = (base + rng.choice([0.5, 0.5, 0.25, 0.75, 0.49, 0.51])) * unit
        text = repr(round(x, max(digits + 3, 0))) if digits >= -3 else repr(x)
        sign = rng.choice(['', '-'])
        ops.append(['set', addr(r, 1), text])
        form = rng.choice([f'=ROUND({sign}A{r},{digits})', f'=ROUND(A{r}*1,{digits}.7)',
                           f'=ROUND({sign}{text.lstrip("-") or "0"},{digits})'])
        ops.append(['set', addr(r, 2), form])
        view += [addr(r, 1), addr(r, 2)]
    ops.append(['snap', view])
    return ops


def python_value(py):
    try:
        value = eval(py, {'__builtins__': {}})  # noqa: S307 - generated arithmetic only
    except ZeroDivisionError:
        return ('E', '#DIV/0!')
    except OverflowError:
        return ('E', '#VALUE!')
    if not math.isfinite(value):
        return ('E', '#VALUE!')
    return ('N', float(value))


# ----------------------------------------------------------------------------------------------------------
# hand-written scenarios (expected values come from the oracle; key ones are asserted literally below)
# ----------------------------------------------------------------------------------------------------------

def S(*cells):
    return ['snap', list(cells)]


HAND = {
    'number-input-forms': [['set', 'A1', '1.50'], ['set', 'A2', '1e3'], ['set', 'A3', '.5'], ['set', 'A4', '5.'],
                           ['set', 'A5', '-007'], ['set', 'A6', ' 5'], ['set', 'A7', '5 '], ['set', 'A8', '1,5'],
                           ['set', 'A9', '+2'], ['set', 'A10', '0x10'], ['set', 'A11', 'TRUE'],
                           ['set', 'A12', '1e'], ['set', 'A13', '١٢'],
                           S(*[f'A{i}' for i in range(1, 14)]), ['inputs', ['A1', 'A2', 'A6']]],
    'display-formatting': [['set', 'A1', '=1/3'], ['set', 'A2', '=2/3*3'], ['set', 'A3', '=10^15'],
                           ['set', 'A4', '=10^14*9.99'], ['set', 'A5', '=0.1+0.2'], ['set', 'A6', '=-0.5*0'],
                           ['set', 'A7', '=1e-7'], ['set', 'A8', '=123456789012345678'], ['set', 'A9', '=2^0.5'],
                           ['set', 'A10', '=-1/3'], ['set', 'A11', '=1e300*1e300'], ['set', 'A12', '=1/0'],
                           S(*[f'A{i}' for i in range(1, 13)])],
    'precedence-and-associativity': [['set', 'A1', '=1+2*3'], ['set', 'A2', '=(1+2)*3'], ['set', 'A3', '=2^3^2'],
                                     ['set', 'A4', '=-2^2'], ['set', 'A5', '=10-4-3'], ['set', 'A6', '=24/4/2'],
                                     ['set', 'A7', '=1+2&3+4'], ['set', 'A8', '=1<2=TRUE'],
                                     ['set', 'A9', '=2*-3'], ['set', 'A10', '=--2'], ['set', 'A11', '=2^-1'],
                                     ['set', 'A12', '=1+2>2+0'], ['set', 'A13', '= 1 +\t2 '],
                                     ['set', 'A14', '=+3'], ['set', 'A15', '=2^-1^2'],
                                     S(*[f'A{i}' for i in range(1, 16)])],
    'empty-cell-coercion': [['set', 'A1', '=B1'], ['set', 'A2', '=B1+1'], ['set', 'A3', '=B1&"x"'],
                            ['set', 'A4', '=B1=0'], ['set', 'A5', '=B1=""'], ['set', 'A6', '=B1=FALSE'],
                            ['set', 'A7', '=B1<1'], ['set', 'A8', '=B1=B2'], ['set', 'A9', '=LEN(B1)'],
                            ['set', 'A10', '=IF(B1,1,2)'], ['set', 'A11', '=-B1'], ['set', 'A12', '=B1<"a"'],
                            S(*[f'A{i}' for i in range(1, 13)])],
    'comparison-across-types': [['set', 'B1', 'apple'], ['set', 'B2', 'APPLE'], ['set', 'B3', '10'],
                                ['set', 'A1', '=B1=B2'], ['set', 'A2', '=B3<B1'], ['set', 'A3', '=B1<TRUE'],
                                ['set', 'A4', '="b">"A"'], ['set', 'A5', '="10"=B3'], ['set', 'A6', '=FALSE<TRUE'],
                                ['set', 'A7', '=1=TRUE'], ['set', 'A8', '="abc"<"abd"'], ['set', 'A9', '=2<>2'],
                                ['set', 'A10', '="a"<"B"'], ['set', 'A11', '="Z"<"a"'],
                                S(*[f'A{i}' for i in range(1, 12)])],
    'text-in-arithmetic': [['set', 'B1', 'abc'], ['set', 'B2', 'TRUE'], ['set', 'A1', '=B1+1'],
                           ['set', 'A2', '="3"+1'], ['set', 'A3', '=TRUE+TRUE'], ['set', 'A4', '=B2+1'],
                           ['set', 'A5', '=-"x"'], ['set', 'A6', '=1&TRUE&B1'], ['set', 'A7', '=2.50&""'],
                           S(*[f'A{i}' for i in range(1, 8)])],
    'error-propagation-order': [['set', 'A1', '=1/0+B9'], ['set', 'A2', '="x"+1/0'], ['set', 'A3', '=FOO()+1/0'],
                                ['set', 'A4', '=1/0&FOO()'], ['set', 'A5', '=1/0=1/0'],
                                ['set', 'A6', '=SUM(1/0,FOO())'], ['set', 'A7', '=IF(1/0,FOO(),2)'],
                                ['set', 'A8', '=SUM(B1:B3,1/0)'], ['set', 'B2', '=FOO()'],
                                ['set', 'A9', '=SUM(B1:B3,1/0)'], ['set', 'A10', '=COUNT(B1:B3,1/0,1)'],
                                S(*[f'A{i}' for i in range(1, 11)])],
    'power-edge-cases': [['set', 'A1', '=0^0'], ['set', 'A2', '=0^-1'], ['set', 'A3', '=(-8)^(1/3)'],
                         ['set', 'A4', '=(-2)^3'], ['set', 'A5', '=4^0.5'], ['set', 'A6', '=10^400'],
                         ['set', 'A7', '=(-2)^-2'], ['set', 'A8', '=0^0.5'], S(*[f'A{i}' for i in range(1, 9)])],
    'sum-family-ignores-text-in-ranges': [
        ['set', 'B1', '1'], ['set', 'B2', 'x'], ['set', 'B3', 'TRUE'], ['set', 'B4', '=TRUE'], ['set', 'B5', '4'],
        ['set', 'A1', '=SUM(B1:B6)'], ['set', 'A2', '=SUM(B1,B2,B3)'], ['set', 'A3', '=SUM(TRUE,2)'],
        ['set', 'A4', '=SUM("x",1)'], ['set', 'A5', '=AVERAGE(B1:B6)'], ['set', 'A6', '=MIN(B1:B6)'],
        ['set', 'A7', '=MAX(B2:B3)'], ['set', 'A8', '=COUNT(B1:B6,1,"2",TRUE)'], ['set', 'A9', '=AVERAGE(B2:B3)'],
        ['set', 'A10', '=SUM((B2))'], ['set', 'A11', '=SUM((B4))'], ['set', 'A12', '=SUM(B6)'],
        ['set', 'A13', '=MIN(B6:B9)'], ['set', 'A14', '=SUM(B5:B1)'], S(*[f'A{i}' for i in range(1, 15)])],
    'and-or-not': [['set', 'B1', '1'], ['set', 'B2', 'x'], ['set', 'B3', 'FALSE'],
                   ['set', 'A1', '=AND(B1:B3)'], ['set', 'A2', '=OR(B2)'], ['set', 'A3', '=AND(TRUE,1,2)'],
                   ['set', 'A4', '=OR(0,FALSE)'], ['set', 'A5', '=AND("x")'], ['set', 'A6', '=NOT(0)'],
                   ['set', 'A7', '=NOT("x")'], ['set', 'A8', '=NOT(B9)'], ['set', 'A9', '=OR(B2,B9)'],
                   ['set', 'A10', '=AND(B1:B3,=1)'], ['set', 'A11', '=and(true,TRUE)'], ['set', 'A12', '=NOT(B3)'],
                   S(*[f'A{i}' for i in range(1, 13)])],
    'if-is-lazy': [['set', 'A1', '=IF(TRUE,1,1/0)'], ['set', 'A2', '=IF(FALSE,1/0,"no")'], ['set', 'A3', '=IF(0,1)'],
                   ['set', 'A4', '=IF("x",1,2)'], ['set', 'A5', '=IF(B1,1,2)'], ['set', 'A6', '=IF(1,2,3,4)'],
                   ['set', 'A7', '=IF(2,B1)'], ['set', 'A8', '=IF(TRUE,FOO(),1)'], ['set', 'A9', '=IF(A1>0,"yes")'],
                   S(*[f'A{i}' for i in range(1, 10)])],
    'round-half-away-from-zero': [['set', 'A1', '=ROUND(2.5,0)'], ['set', 'A2', '=ROUND(-2.5,0)'],
                                  ['set', 'A3', '=ROUND(0.125,2)'], ['set', 'A4', '=ROUND(2.675,2)'],
                                  ['set', 'A5', '=ROUND(1234.5,-2)'], ['set', 'A6', '=ROUND(1.99,1.9)'],
                                  ['set', 'A7', '=ROUND(15,-1)'], ['set', 'A8', '=ROUND(-0.05,1)'],
                                  ['set', 'A9', '=ROUND("x",1)'], ['set', 'A10', '=ROUND(1.5,-0.9)'],
                                  ['set', 'A11', '=ROUND(1)'], ['set', 'A12', '=ROUND(0.5+0.5*TRUE,0)'],
                                  S(*[f'A{i}' for i in range(1, 13)])],
    'len-and-concat': [['set', 'B1', '1.50'], ['set', 'B2', 'ab'], ['set', 'A1', '=LEN(B1)'],
                       ['set', 'A2', '=LEN(TRUE)'], ['set', 'A3', '=CONCAT(B1:B3,"-",TRUE)'], ['set', 'A4', '=LEN("")'],
                       ['set', 'A5', '=CONCAT(1/0)'], ['set', 'A6', '=LEN(B1:B2)'], ['set', 'A7', '=LEN(1/3)'],
                       ['set', 'A8', '=CONCAT()'], ['set', 'A9', '=LEN("say ""hi""")'],
                       S(*[f'A{i}' for i in range(1, 10)])],
    'names-and-syntax-errors': [['set', 'A1', '=FOO(1)'], ['set', 'A2', '=x1y'], ['set', 'A3', '=1+'],
                                ['set', 'A4', '=SUM(1,'], ['set', 'A5', '=A1:'], ['set', 'A6', '=ZZZ1'],
                                ['set', 'A7', '=A10001'], ['set', 'A8', '=AAA1+1'], ['set', 'A9', '=sum(1,2)'],
                                ['set', 'A10', '=Sum (1,2)'], ['set', 'A11', '=1 2'], ['set', 'A12', '=#REF!'],
                                ['set', 'A13', '=#REF!+1'], ['set', 'A14', '=B1:B2'], ['set', 'A15', '=B1:B2+1'],
                                ['set', 'A16', '=TRUE()'], ['set', 'A17', '=.5'], ['set', 'A18', '=1.'],
                                ['set', 'A19', '=A1 :A2'], ['set', 'A20', '=ZZ10000'], ['set', 'A21', '='], ['set', 'A22', '=TRUE ()'],
                                ['set', 'A23', '=false( )'],
                                S(*[f'A{i}' for i in range(1, 24)])],
    'dependents-update-transitively': [['set', 'A1', '1'], ['set', 'A2', '=A1*2'], ['set', 'A3', '=A2+A1'],
                                       ['set', 'A4', '=SUM(A1:A3)'], ['set', 'B1', '=A4&"!"'],
                                       S('A1', 'A2', 'A3', 'A4', 'B1'), ['set', 'A1', '5'],
                                       S('A1', 'A2', 'A3', 'A4', 'B1'), ['set', 'A1', ''],
                                       S('A1', 'A2', 'A3', 'A4', 'B1'), ['set', 'A2', 'text'],
                                       S('A1', 'A2', 'A3', 'A4', 'B1')],
    'range-picks-up-new-cells': [['set', 'A1', '=SUM(B1:B5)'], ['set', 'A2', '=COUNT(B1:C9)'], S('A1', 'A2'),
                                 ['set', 'B3', '4'], S('A1', 'A2'), ['set', 'C9', '=B3'], S('A1', 'A2'),
                                 ['set', 'B3', 'x'], S('A1', 'A2', 'C9')],
    'cycle-members-and-dependents': [
        ['set', 'A1', '=B1+1'], ['set', 'B1', '=C1+1'], ['set', 'C1', '=A1+1'], ['set', 'D1', '=A1'],
        ['set', 'E1', '=COUNT(A1:C1)'], ['set', 'F1', '=IF(TRUE,1,A1)'], ['set', 'G1', '=G1'],
        ['set', 'H1', '=SUM(H1:H2)'], S('A1', 'B1', 'C1', 'D1', 'E1', 'F1', 'G1', 'H1'),
        ['set', 'C1', '5'], S('A1', 'B1', 'C1', 'D1', 'E1', 'F1', 'G1', 'H1')],
    'cycle-through-untaken-if-branch': [['set', 'A1', '=IF(FALSE,B1,1)'], ['set', 'B1', '=A1'], S('A1', 'B1'),
                                        ['set', 'C1', '=IF(TRUE,1,D1)'], ['set', 'D1', '=C1+1'], S('C1', 'D1'),
                                        ['set', 'B1', '2'], S('A1', 'B1', 'C1', 'D1')],
    'syntax-error-formula-has-no-references': [['set', 'A1', '=B1+'], ['set', 'B1', '=A1'], S('A1', 'B1'),
                                               ['set', 'C1', '=FOO(D1)'], ['set', 'D1', '=C1'], S('C1', 'D1')],
    'insert-rows-rewrites-references': [
        ['set', 'A1', '1'], ['set', 'A2', '2'], ['set', 'A3', '3'], ['set', 'B1', '=SUM(A1:A3)'],
        ['set', 'B2', '=a3*$A$2'], ['set', 'B5', '=SUM(A3:A1)+A$1'], ['insert_rows', 2, 2],
        ['inputs', ['B1', 'B4', 'B7', 'A5']], S('B1', 'B4', 'B7', 'A5'), ['insert_rows', 1, 1],
        ['inputs', ['B2', 'B5', 'B8']], ['insert_rows', 9, 3], ['inputs', ['B2', 'B5', 'B8']]],
    'delete-rows-makes-ref-errors': [
        ['set', 'A1', '1'], ['set', 'A2', '2'], ['set', 'A3', '3'], ['set', 'A4', '4'], ['set', 'B1', '=A2*10'],
        ['set', 'B6', '=SUM(A1:A4)'], ['set', 'B7', '=SUM(A2:A3)'], ['set', 'B8', '=A4+A1'],
        ['set', 'B9', '="A2 is "&A2'], ['delete_rows', 2, 2],
        ['inputs', ['B1', 'B4', 'B5', 'B6', 'B7', 'A2']], S('B1', 'B4', 'B5', 'B6', 'B7', 'A2'), ['csv']],
    'delete-columns-and-insert-columns': [
        ['set', 'A1', '1'], ['set', 'B1', '2'], ['set', 'C1', '3'], ['set', 'D1', '=SUM(A1:C1)'],
        ['set', 'E1', '=B1+$C1'], ['set', 'A2', '=c1&"|"&$B$1'], ['delete_cols', 'B', 1],
        ['inputs', ['A2', 'C1', 'D1']], S('A2', 'C1', 'D1'), ['insert_cols', 'a', 2],
        ['inputs', ['C2', 'E1', 'F1']], S('C2', 'E1', 'F1'), ['delete_cols', 'A', 4], ['inputs', ['A1', 'B1']],
        S('A1', 'B1'), ['csv']],
    'structural-rewrite-keeps-other-text': [
        ['set', 'A5', '=sum( a1 , "A1&B2" ) & Foo(B2)'], ['set', 'A6', '=a1:b2'], ['set', 'A7', '=1+'],
        ['set', 'A8', 'B1+A1'], ['set', 'A9', '=$a$1+A$1+$A1'], ['insert_rows', 1, 1],
        ['inputs', ['A6', 'A7', 'A8', 'A9', 'A10']]],
    'copy-shifts-relative-references': [
        ['set', 'A1', '1'], ['set', 'A2', '2'], ['set', 'B1', '=A1+$A$1+A$1+$A1'], ['copy', 'B1', 'C2'],
        ['copy', 'B1', 'B2'], ['set', 'D1', '=SUM(A1:A2)'], ['copy', 'D1', 'E3'], ['copy', 'B1', 'A1'],
        ['inputs', ['C2', 'B2', 'E3', 'A1']], S('C2', 'B2', 'E3', 'A1')],
    'copy-out-of-sheet-gives-ref-error': [
        ['set', 'B2', '=A1+1'], ['set', 'C3', '=SUM(A1:B2)'], ['copy', 'B2', 'A1'], ['copy', 'C3', 'B3'],
        ['set', 'D1', '=$A1&D1'], ['copy', 'D1', 'D10000'], ['copy', 'C3', 'C2'],
        ['inputs', ['A1', 'B3', 'D10000', 'C2']], S('A1', 'B3', 'D10000', 'C2')],
    'copy-of-constants-and-empty': [['set', 'A1', '1.50'], ['set', 'A2', 'hi'], ['set', 'B1', 'x'],
                                    ['set', 'C1', '=A1'], ['copy', 'A1', 'B1'], ['copy', 'A2', 'B2'],
                                    ['copy', 'Z9', 'A1'], ['copy', 'A1', 'C1'], ['copy', 'Q1', 'Q2'],
                                    ['inputs', ['A1', 'B1', 'B2', 'C1']], S('A1', 'B1', 'B2', 'C1'), ['csv']],
    'csv-quoting-and-shape': [['csv'], ['set', 'B3', 'a,b'], ['set', 'A1', 'say "hi"'], ['set', 'C2', 'x\ny'],
                              ['set', 'A2', '=1/4'], ['set', 'C1', '=TRUE'], ['csv'], ['set', 'B3', ''], ['csv'],
                              ['set', 'C2', ''], ['set', 'C1', ''], ['set', 'A2', ''], ['set', 'A1', ''], ['csv']],
    'clearing-and-overwriting': [['set', 'A1', '=B1'], ['set', 'B1', '3'], S('A1'), ['set', 'B1', ''], S('A1', 'B1'),
                                 ['set', 'A1', 'plain'], ['set', 'B1', '9'], S('A1', 'B1'), ['set', 'A1', '=B1*2'],
                                 ['set', 'B1', '=A1'], S('A1', 'B1'), ['set', 'A1', '1'], S('A1', 'B1'),
                                 ['inputs', ['A1', 'B1', 'C1']]],
    'bad-arguments-raise': [['error', 'ValueError', 'set', ['A0', '1']], ['error', 'ValueError', 'set', ['AAA1', '1']],
                            ['error', 'ValueError', 'value', ['B10001']], ['error', 'ValueError', 'display', ['1A']],
                            ['error', 'ValueError', 'get_input', ['']], ['error', 'TypeError', 'set', ['A1', 5]],
                            ['error', 'ValueError', 'insert_rows', [0]], ['error', 'ValueError', 'delete_cols', ['A1']],
                            ['error', 'ValueError', 'insert_cols', ['B', 0]], ['error', 'ValueError', 'set', ['A$1', '1']],
                            ['error', 'ValueError', 'copy', ['A1', 'ZZZ9']], ['error', 'ValueError', 'set', [' A1', '1']],
                            ['set', 'a1', '7'], S('A1'), ['inputs', ['a1']]],
    'lowercase-addresses-and-functions': [['set', 'b2', '3'], ['set', 'c3', '=b2*2+sum(B1:b2)'],
                                          ['set', 'C4', '=round(c3/7, 2)'], S('B2', 'c3', 'C4'),
                                          ['inputs', ['C3']]],
    'large-coordinates': [['set', 'ZZ10000', '5'], ['set', 'A1', '=ZZ10000*2'], ['set', 'AB27', '=A1+$ZZ$10000'],
                          ['set', 'Z1', '=SUM(ZY9999:ZZ10000)'], ['set', 'Z2', '=SUM(Z9990:Z9999)'],
                          S('ZZ10000', 'A1', 'AB27', 'Z1'), ['error', 'ValueError', 'insert_rows', [1, 1]],
                          ['error', 'ValueError', 'insert_cols', ['B', 1]], ['inputs', ['A1', 'AB27', 'Z1']],
                          ['set', 'ZZ10000', ''], ['insert_rows', 1, 1], ['insert_cols', 'ZZ', 1],
                          ['inputs', ['A2', 'AB28', 'Z2', 'Z3']], S('A2', 'AB28', 'Z2', 'Z3')],
    'insert-inside-and-at-range-edges': [
        ['set', 'A2', '1'], ['set', 'A3', '2'], ['set', 'A4', '3'], ['set', 'C1', '=SUM(A2:A4)'],
        ['set', 'C2', '=SUM(A4:A2)'], ['insert_rows', 5, 1], ['insert_rows', 2, 1], ['insert_rows', 4, 1],
        ['set', 'A4', '10'], ['inputs', ['C1', 'C3']], S('C1', 'C3')],
    'delete-range-edges': [
        ['set', 'D1', '=SUM(A2:A5)'], ['set', 'D2', '=SUM(A5:A2)'], ['set', 'D3', '=SUM(A3:A3)'],
        ['set', 'D4', '=SUM(B2:C2)'], ['set', 'D5', '=A2+SUM(A1:B1)'], ['delete_rows', 2, 1],
        ['inputs', ['D1', 'D2', 'D3', 'D4', 'D5']], ['delete_rows', 3, 3], ['inputs', ['D1', 'D2']],
        ['delete_cols', 'B', 1], ['inputs', ['C1', 'C2']]],
}


def _shift_address(a, dr, dc):
    row, col = parse_addr(a)
    if not (row + dr <= MAX_ROW and col + dc <= MAX_COL):
        raise Bad('out of sheet')
    return addr(row + dr, col + dc)


def _shift_text(text, dr, dc):
    if not text.startswith('='):
        return text
    body = text[1:]
    try:
        toks = lex(body)
    except Bad:
        return text

    def moved(written):
        m = re.fullmatch(r'(\$?)([A-Za-z]{1,2})(\$?)([0-9]+)', written)
        row, col = int(m.group(4)) + dr, col_index(m.group(2)) + dc
        if not in_sheet([row, col]):
            raise Bad('out of sheet')
        letters = col_letters(col)
        if m.group(2).islower():
            letters = letters.lower()
        return m.group(1) + letters + m.group(3) + str(row)

    pieces, last = [], 0
    for kind, value, start, end in toks:
        if kind in ('ref', 'range'):
            pieces.append(body[last:start])
            pieces.append(':'.join(moved(part) for part in body[start:end].split(':')))
            last = end
    pieces.append(body[last:])
    return '=' + ''.join(pieces)


def translate(ops, dr, dc):
    """The same scenario moved down by dr rows and right by dc columns (references, addresses and structural
    positions included), so hand-written scenarios use different cells for every seed. None if impossible."""
    out = []
    try:
        for op in ops:
            kind = op[0]
            if kind == 'set':
                out.append(['set', _shift_address(op[1], dr, dc), _shift_text(op[2], dr, dc)])
            elif kind == 'copy':
                out.append(['copy', _shift_address(op[1], dr, dc), _shift_address(op[2], dr, dc)])
            elif kind in ('insert_rows', 'delete_rows'):
                out.append([kind, op[1] + dr, op[2]])
            elif kind in ('insert_cols', 'delete_cols'):
                out.append([kind, col_letters(col_index(op[1]) + dc), op[2]])
            elif kind in ('snap', 'inputs'):
                out.append([kind, [_shift_address(a, dr, dc) for a in op[1]]])
            else:
                out.append(op)
    except Bad:
        return None
    return out


def hand_cases(rng):
    out = []
    for name, ops in HAND.items():
        moved = translate(ops, rng.choice([0, 0, rng.randint(1, 30)]), rng.choice([0, rng.randint(1, 4)]))
        if moved is not None and name != 'bad-arguments-raise':
            ops = moved
        out.append({'name': 'hand-' + name, 'ops': ops})
    return out


# literal expectations that pin the oracle (and therefore the reference) to the statement
PINNED = {
    ('hand-precedence-and-associativity', 0): [('N', 7.0), ('N', 9.0), ('N', 512.0), ('N', 4.0), ('N', 3.0),
                                               ('N', 3.0), ('T', '37'), ('B', True), ('N', -6.0), ('N', 2.0),
                                               ('N', 0.5), ('B', True), ('N', 3.0), ('N', 3.0), ('N', 2.0)],
    ('hand-round-half-away-from-zero', 0): [('N', 3.0), ('N', -3.0), ('N', 0.13), ('N', 2.68), ('N', 1200.0),
                                            ('N', 2.0), ('N', 20.0), ('N', -0.1), ('E', '#VALUE!'), ('N', 2.0),
                                            ('E', '#VALUE!'), ('N', 1.0)],
    ('hand-cycle-members-and-dependents', 0): [('E', '#CYCLE!')] * 4 + [('N', 0.0), ('N', 1.0), ('E', '#CYCLE!'),
                                                                        ('E', '#CYCLE!')],
    ('hand-cycle-through-untaken-if-branch', 0): [('E', '#CYCLE!'), ('E', '#CYCLE!')],
    ('hand-empty-cell-coercion', 0): [('N', 0.0), ('N', 1.0), ('T', 'x'), ('B', True), ('B', True), ('B', True),
                                      ('B', True), ('B', True), ('N', 0.0), ('N', 2.0), ('N', 0.0), ('B', True)],
    ('hand-sum-family-ignores-text-in-ranges', 0): [('N', 5.0), ('N', 1.0), ('N', 3.0), ('E', '#VALUE!'),
                                                    ('N', 2.5), ('N', 1.0), ('N', 0.0), ('N', 3.0), ('E', '#DIV/0!'),
                                                    ('E', '#VALUE!'), ('N', 1.0), ('N', 0.0), ('N', 0.0), ('N', 5.0)],
}


def _assert_pins(name, results):
    for (case, index), values in PINNED.items():
        if case == name:
            got = [tuple(item[0]) if item[0] is not None else None for item in results[index]]
            assert got == values, (case, got)


# ----------------------------------------------------------------------------------------------------------
# performance scenarios (timed by the driver against a CPU budget)
# ----------------------------------------------------------------------------------------------------------

def perf_incremental(rng):
    """1500 formulas over 300 inputs; 2000 single-cell edits must not recompute the whole sheet."""
    ops = []
    for r in range(1, 301):
        ops.append(['set', addr(r, 1), str(rng.randint(1, 50))])
    for r in range(1, 301):
        for c in range(2, 7):
            a = addr(rng.randint(1, 300), 1)
            b = addr(rng.randint(1, 300), 1)
            ops.append(['set', addr(r, c), f'={a}*{c}+{b}-{addr(r, c - 1)}/4' if c > 2 else f'={a}+{b}'])
    view = [addr(rng.randint(1, 300), rng.randint(1, 6)) for _ in range(30)]
    for step in range(2000):
        ops.append(['set', addr(rng.randint(1, 300), 1), str(rng.randint(1, 50))])
        if step % 250 == 249:
            ops.append(['snap', view])
    return ops


def perf_long_chain(rng):
    """A 10000-cell chain that is re-rooted: evaluation depth must not hit Python's recursion limit."""
    n = 10000
    ops = [['set', 'A1', '1']]
    for r in range(2, n + 1):
        ops.append(['set', addr(r, 1), f'=A{r - 1}+{rng.randint(1, 3)}'])
    view = ['A1', 'A2', 'A5000', 'A9999', 'A10000']
    ops.append(['snap', view])
    for _ in range(4):
        ops.append(['set', 'A1', str(rng.randint(1, 9))])
        ops.append(['snap', view])
    ops.append(['set', 'B1', '=A10000-A1'])
    ops.append(['set', 'A1', '=B1'])
    ops.append(['snap', view + ['B1']])
    ops.append(['set', 'A1', '0'])
    ops.append(['snap', view + ['B1']])
    return ops


def perf_ranges(rng):
    """Range sums over a column that keeps changing."""
    ops = []
    for r in range(1, 401):
        ops.append(['set', addr(r, 1), str(rng.randint(-9, 9))])
    for r in range(1, 21):
        top = rng.randint(1, 200)
        ops.append(['set', addr(r, 2), f'=SUM(A{top}:A{top + 199})+COUNT(A1:A100)'])
    ops.append(['set', 'C1', '=SUM(B1:B20)'])
    view = ['B1', 'B7', 'B20', 'C1']
    for step in range(300):
        ops.append(['set', addr(rng.randint(1, 400), 1), str(rng.randint(-9, 9))])
        if step % 60 == 59:
            ops.append(['snap', view])
    return ops


def perf_cycles(rng):
    """A 3000-cell ring that is closed and opened repeatedly."""
    n = 3000
    ops = [['set', addr(r, 1), f'=A{r - 1}+1'] for r in range(2, n + 1)]
    view = ['A1', 'A2', 'A1500', f'A{n}']
    for _ in range(5):
        ops.append(['set', 'A1', f'=A{n}'])
        ops.append(['snap', view])
        ops.append(['set', 'A1', str(rng.randint(1, 9))])
        ops.append(['snap', view])
    return ops


def perf_structure(rng):
    """Row and column insertions and deletions in a sheet with 1000 formulas."""
    ops = []
    for r in range(1, 251):
        ops.append(['set', addr(r, 1), str(r)])
        for c in range(2, 6):
            ops.append(['set', addr(r, c), f'={addr(r, c - 1)}+$A$1+SUM(A{max(1, r - 3)}:A{r})'])
    view = ['A1', 'E1', 'E120', 'E250', 'B5']
    for _ in range(5):
        op = rng.choice(['insert_rows', 'delete_rows'])
        ops.append([op, rng.randint(2, 200), rng.randint(1, 3)])
        ops.append(['snap', view])
    ops.append(['insert_cols', 'B', 1])
    ops.append(['delete_cols', 'C', 1])
    ops.append(['snap', view])
    return ops


PERF = {'perf-incremental-edits': perf_incremental, 'perf-long-chain': perf_long_chain,
        'perf-range-sums': perf_ranges, 'perf-ring-closing': perf_cycles, 'perf-structural-edits': perf_structure}


# ----------------------------------------------------------------------------------------------------------
# build / compare
# ----------------------------------------------------------------------------------------------------------

def _plain(value):
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def build(rng):
    cases, expected = [], {}

    def add(case):
        results = run_oracle(case['ops'])
        cases.append(case)
        expected[case['name']] = _plain(results)
        return results

    for case in hand_cases(rng):
        results = add(case)
        _assert_pins(case['name'], results)
    kinds = ['mixed', 'functions', 'cycles', 'structure', 'copy', 'mixed']
    for index in range(150):
        kind = kinds[index % len(kinds)]
        add({'name': f'random-{kind}-{index:03d}', 'ops': random_ops(rng, kind)})
    for index in range(15):
        add({'name': f'cycle-ring-{index:02d}', 'ops': cycle_ops(rng)})
    for index in range(20):
        ops, checks = arith_ops(rng)
        results = add({'name': f'arithmetic-{index:02d}', 'ops': ops})
        for (a, py), item in zip(checks, results[-1]):
            want = python_value(py)
            got = tuple(item[0])
            assert got[0] == want[0] and (got[0] != 'N' or got[1] == want[1]), (a, py, got, want)
    for index in range(10):
        add({'name': f'rounding-{index:02d}', 'ops': rounding_ops(rng)})
    for name, make in PERF.items():
        case = {'name': name, 'ops': make(rng), 'timed': True}
        add(case)
    return cases, expected, {}


def _same_value(got, want):
    if want is None or got is None:
        return got is None and want is None
    if not isinstance(got, (list, tuple)) or len(got) != 2 or got[0] != want[0]:
        return False
    if want[0] == 'N':
        return isinstance(got[1], float) and math.isclose(got[1], want[1], rel_tol=1e-9, abs_tol=1e-12)
    return got[1] == want[1]


def compare(case, observation, expected):
    if not isinstance(observation, dict):
        return 'malformed: observation is not an object'
    if observation.get('too_slow'):
        return (f'too slow: used {observation.get("cpu_seconds")} s of CPU time, budget '
                f'{observation.get("cpu_budget")} s')
    if observation.get('timeout'):
        return 'timeout: the operations did not finish within the time limit'
    if observation.get('import_error'):
        return 'import: ' + str(observation['import_error'])[:200]
    results = observation.get('results')
    if not isinstance(results, list):
        return 'malformed: results missing'
    observing = [op for op in case['ops'] if op[0] in OBSERVING]
    for index, (op, want) in enumerate(zip(observing, expected)):
        if index >= len(results):
            crash = observation.get('crash') or 'stopped early'
            return f'crash: before observation {index + 1} ({op[0]}): {str(crash)[:200]}'
        got = results[index]
        where = f'observation {index + 1}'
        if op[0] == 'snap':
            if not isinstance(got, list) or len(got) != len(want):
                return f'malformed: {where} has the wrong shape'
            for a, g, w in zip(op[1], got, want):
                if isinstance(g, dict) and 'crash' in g:
                    return f'crash: {where}, cell {a}: {str(g["crash"])[:160]}'
                if not _same_value(g[0], w[0]):
                    return f'value: cell {a} at {where} (got {g[0]!r})'
                if g[1] != w[1]:
                    return f'display: cell {a} at {where} (got {g[1]!r})'
        elif op[0] == 'inputs':
            if not isinstance(got, list) or len(got) != len(want):
                return f'malformed: {where} has the wrong shape'
            for a, g, w in zip(op[1], got, want):
                if g != w:
                    return f'input text: cell {a} at {where} (got {g!r})'
        elif op[0] == 'csv':
            if got != want:
                return f'csv: to_csv() output differs at {where}'
        elif op[0] == 'error':
            if got != want:
                return f'argument check: {op[2]}{tuple(op[3])!r} raised {got}'
    if len(results) < len(observing):
        crash = observation.get('crash') or 'stopped early'
        return f'crash: {str(crash)[:200]}'
    return None
