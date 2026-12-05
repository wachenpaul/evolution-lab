"""Hidden check for mini-sql: random schemas, data and queries; sqlite3 is the oracle (trusted side).

Generated queries stay inside the specified subset: no TEXT/number mixing, REAL values are multiples of
0.25 so sums are exact in any order, no REAL division inside SUM/AVG, no REAL in || or %, LIMIT only with an
ORDER BY over every result column, no bare columns in aggregate queries, scalar subqueries are aggregates
(exactly one row), UPDATE never touches PRIMARY KEY/UNIQUE columns.
"""
from __future__ import annotations

import json
import sqlite3

WORDS = ['apple', 'Apple', 'APPLE', 'banana', 'cherry', 'date', 'fig', 'grape', 'kiwi', 'lemon', 'a_b', 'axb',
         '50%', 'x', '', 'Zed', 'zed', 'mango tree', "o'clock", 'b']
PATTERNS = ['a%', '%e', '%an%', '_pple', 'A%', '%', '_', 'a_b', '%%', '50%', '%a%e%', '__', 'ZED', 'b%',
            '%r', 'x%', 'm%e']
TYPES = {'INT': 'INTEGER', 'REAL': 'REAL', 'TEXT': 'TEXT'}
COLUMN_POOL = [('qty', 'INT'), ('n', 'INT'), ('score', 'INT'), ('price', 'REAL'), ('weight', 'REAL'),
               ('name', 'TEXT'), ('city', 'TEXT'), ('tag', 'TEXT')]
TABLE_NAMES = ['emp', 'dept', 'orders', 'items', 'people', 'sales', 'stock', 'notes']

# precedence levels used when printing expressions
OR, AND, NOT, EQ, CMP, ADD, MUL, CAT, UNARY, ATOM = range(1, 11)


def q(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def lit(value) -> str:
    if value is None:
        return 'NULL'
    if isinstance(value, str):
        return q(value)
    return repr(value)


class Col:
    def __init__(self, ref, type_, nullable=True, small=False):
        self.ref, self.type, self.nullable, self.small = ref, type_, nullable, small


class Table:
    def __init__(self, name, columns, rows):
        self.name, self.columns, self.rows = name, columns, rows  # columns: [(name, type, notnull, pk)]

    def cols(self, qualifier=None):
        prefix = '' if qualifier is None else qualifier + '.'
        return [Col(prefix + name, type_, not notnull and not pk, name in ('k', 'id'))
                for name, type_, notnull, pk in self.columns]


def rand_value(rng, type_, name):
    if type_ == 'INT':
        if name in ('k', 'grp'):
            return rng.randint(0, 5)
        return rng.randint(-5, 30) if rng.random() < 0.85 else rng.choice([0, 1, 2])
    if type_ == 'REAL':
        return rng.randint(-40, 200) / 4
    return rng.choice(WORDS)


def make_table(rng, name, min_rows=0):
    columns = [('id', 'INT', True, True), ('k', 'INT', False, False)]
    for col, type_ in rng.sample(COLUMN_POOL, rng.randint(1, 3)):
        columns.append((col, type_, rng.random() < 0.25, False))
    count = rng.choice([0] + [rng.randint(max(1, min_rows), 12)] * 9) if min_rows == 0 else rng.randint(min_rows, 12)
    ids = rng.sample(range(0, 40), count)
    rows = []
    for index in range(count):
        row = [ids[index]]
        for col, type_, notnull, _ in columns[1:]:
            if not notnull and rng.random() < 0.2:
                row.append(None)
            else:
                row.append(rand_value(rng, type_, col))
        rows.append(row)
    # duplicates of non-key values make GROUP BY and DISTINCT interesting
    for row in rows[1:]:
        if rng.random() < 0.3:
            other = rng.choice(rows)
            position = rng.randrange(1, len(columns))
            row[position] = other[position]
    return Table(name, columns, rows)


def create_sql(table: Table) -> str:
    parts = []
    for name, type_, notnull, pk in table.columns:
        text = f'{name} {TYPES[type_]}'
        if pk:
            text += ' PRIMARY KEY'
        elif notnull:
            text += ' NOT NULL'
        parts.append(text)
    return f'CREATE TABLE {table.name} ({", ".join(parts)})'


def insert_sqls(rng, table: Table) -> list[str]:
    statements = []
    rows = list(table.rows)
    while rows:
        size = rng.randint(1, 5)
        chunk, rows = rows[:size], rows[size:]
        if rng.random() < 0.5:
            statements.append(f'INSERT INTO {table.name} VALUES '
                              + ', '.join('(' + ', '.join(lit(v) for v in row) + ')' for row in chunk))
        else:
            order = list(range(len(table.columns)))
            rng.shuffle(order)
            # omit nullable columns that are NULL in every row of the chunk
            order = [i for i in order if table.columns[i][2] or table.columns[i][3]
                     or any(row[i] is not None for row in chunk) or rng.random() < 0.5]
            names = ', '.join(table.columns[i][0] for i in order)
            statements.append(f'INSERT INTO {table.name} ({names}) VALUES '
                              + ', '.join('(' + ', '.join(lit(row[i]) for i in order) + ')' for row in chunk))
    return statements


class ExprGen:
    """Typed random expressions. ``cols`` are row-level columns; ``group`` (if set) are group columns and
    aggregate calls become available as leaves."""

    def __init__(self, rng, cols, group=None, subtables=None, outer=None, constants=False):
        self.rng, self.cols, self.group = rng, cols, group
        self.subtables = subtables or []
        self.outer = outer or []
        self.constants = constants
        self.exact = False

    def leaves(self, type_):
        source = self.group if self.group is not None else self.cols
        return [c for c in source if c.type == type_]

    def wrap(self, item, level):
        sql, prec = item
        return f'({sql})' if prec < level else sql

    def gen(self, type_, depth):
        return getattr(self, 'gen_' + type_.lower())(depth)

    def leaf(self, type_):
        rng = self.rng
        candidates = self.leaves(type_)
        if self.group is not None and rng.random() < 0.6:
            return self.aggregate(type_)
        if candidates and rng.random() < 0.8:
            return (rng.choice(candidates).ref, ATOM)
        if type_ == 'INT':
            value = rng.randint(-3, 12)
        elif type_ == 'REAL':
            value = rng.randint(-20, 40) / 4
        else:
            value = rng.choice(WORDS)
        if self.constants and rng.random() < 0.15:
            return ('NULL', ATOM)
        text = lit(value)
        return (text, UNARY if text.startswith('-') else ATOM)

    def aggregate(self, type_):
        rng = self.rng
        inner = ExprGen(rng, self.cols, None, self.subtables, self.outer)
        inner.exact = True
        if type_ == 'INT':
            kind = rng.choice(['count*', 'count', 'countd', 'sum', 'sumd', 'min', 'max'])
            if kind == 'count*':
                return ('COUNT(*)', ATOM)
            if kind in ('count', 'countd'):
                arg = inner.gen(rng.choice(['INT', 'REAL', 'TEXT']), 1)[0]
                return (f'COUNT({"DISTINCT " if kind == "countd" else ""}{arg})', ATOM)
            arg = inner.gen('INT', 1)[0]
            name = {'sum': 'SUM', 'sumd': 'SUM', 'min': 'MIN', 'max': 'MAX'}[kind]
            return (f'{name}({"DISTINCT " if kind == "sumd" else ""}{arg})', ATOM)
        if type_ == 'REAL':
            kind = rng.choice(['avg', 'avg', 'sum', 'min', 'max'])
            arg = inner.gen(rng.choice(['INT', 'REAL']) if kind == 'avg' else 'REAL', 1)[0]
            return (f'{kind.upper()}({arg})', ATOM)
        return (f'{rng.choice(["MIN", "MAX"])}({inner.gen("TEXT", 1)[0]})', ATOM)

    def gen_int(self, depth):
        rng = self.rng
        if depth <= 0:
            return self.leaf('INT')
        kind = rng.choices(['leaf', 'arith', 'divmod', 'neg', 'abs', 'length', 'case', 'coalesce', 'bool', 'sub'],
                           [5, 5, 2, 1, 1, 1, 1, 1, 1, 1 if self.subtables and self.group is None else 0])[0]
        if kind == 'leaf':
            return self.leaf('INT')
        if kind == 'arith':
            op = rng.choice(['+', '-', '*', '+', '-'])
            level = MUL if op == '*' else ADD
            right_depth = 0 if op == '*' else depth - 1
            return (f'{self.wrap(self.gen_int(depth - 1), level)} {op} '
                    f'{self.wrap(self.gen_int(right_depth), level + 1)}', level)
        if kind == 'divmod':
            op = rng.choice(['/', '%'])
            right = self.leaf('INT') if rng.random() < 0.7 else (rng.choice(['0', '2', '3', '-2', '-4']), ATOM)
            if right[0].startswith('-'):
                right = (right[0], UNARY)
            return (f'{self.wrap(self.gen_int(depth - 1), MUL)} {op} {self.wrap(right, MUL + 1)}', MUL)
        if kind == 'neg':
            inner = self.gen_int(depth - 1)
            return (f'-{self.wrap(inner, ATOM) if inner[0].startswith("-") else self.wrap(inner, UNARY)}', UNARY)
        if kind == 'abs':
            return (f'ABS({self.gen_int(depth - 1)[0]})', ATOM)
        if kind == 'length':
            return (f'LENGTH({self.gen_text(depth - 1)[0]})', ATOM)
        if kind == 'case':
            return self.case('INT', depth)
        if kind == 'coalesce':
            args = [self.gen_int(depth - 1)[0] for _ in range(rng.randint(2, 3))]
            return (f'COALESCE({", ".join(args)})', ATOM)
        if kind == 'bool':
            return (f'({self.gen_bool(depth - 1)[0]})', ATOM)
        return self.scalar_subquery('INT')

    def gen_real(self, depth):
        rng = self.rng
        if depth <= 0:
            return self.leaf('REAL')
        kinds = ['leaf', 'arith', 'mixed', 'neg', 'abs', 'case', 'coalesce']
        weights = [5, 3, 3, 1, 1, 1, 1]
        if not self.exact:
            kinds.append('div')
            weights.append(1)
        kind = rng.choices(kinds, weights)[0]
        if kind == 'leaf':
            return self.leaf('REAL')
        if kind in ('arith', 'mixed'):
            op = rng.choice(['+', '-', '*'])
            level = MUL if op == '*' else ADD
            other = self.gen_real(0) if kind == 'arith' else self.gen_int(0)
            left, right = self.gen_real(depth - 1), other
            if rng.random() < 0.5:
                left, right = right, left
            if op == '*':
                left = self.gen_real(0) if kind == 'arith' or left[1] != ATOM else left
            return (f'{self.wrap(left, level)} {op} {self.wrap(right, level + 1)}', level)
        if kind == 'div':
            divisor = rng.choice([self.leaf('REAL'), self.leaf('INT'), ('2.0', ATOM), ('0.5', ATOM)])
            return (f'{self.wrap(self.gen_real(depth - 1), MUL)} / {self.wrap(divisor, MUL + 1)}', MUL)
        if kind == 'neg':
            inner = self.gen_real(depth - 1)
            return (f'-{self.wrap(inner, ATOM) if inner[0].startswith("-") else self.wrap(inner, UNARY)}', UNARY)
        if kind == 'abs':
            return (f'ABS({self.gen_real(depth - 1)[0]})', ATOM)
        if kind == 'case':
            return self.case('REAL', depth)
        return (f'COALESCE({self.gen_real(depth - 1)[0]}, {self.gen_real(0)[0]})', ATOM)

    def gen_text(self, depth):
        rng = self.rng
        if depth <= 0:
            return self.leaf('TEXT')
        kind = rng.choices(['leaf', 'upper', 'lower', 'concat', 'concat_int', 'case', 'coalesce'],
                           [5, 1, 1, 2, 1, 1, 1])[0]
        if kind == 'leaf':
            return self.leaf('TEXT')
        if kind in ('upper', 'lower'):
            return (f'{kind.upper()}({self.gen_text(depth - 1)[0]})', ATOM)
        if kind == 'concat':
            return (f'{self.wrap(self.gen_text(depth - 1), CAT)} || {self.wrap(self.gen_text(0), CAT + 1)}', CAT)
        if kind == 'concat_int':
            return (f'{self.wrap(self.gen_text(depth - 1), CAT)} || {self.wrap(self.gen_int(0), CAT + 1)}', CAT)
        if kind == 'case':
            return self.case('TEXT', depth)
        return (f'COALESCE({self.gen_text(depth - 1)[0]}, {self.gen_text(0)[0]})', ATOM)

    def case(self, type_, depth):
        rng = self.rng
        parts = ['CASE']
        if rng.random() < 0.3:
            subject_type = rng.choice(['INT', 'TEXT'])
            parts.append(self.gen(subject_type, 0)[0])
            for _ in range(rng.randint(1, 3)):
                parts.append(f'WHEN {self.gen(subject_type, 0)[0]} THEN {self.gen(type_, depth - 1)[0]}')
        else:
            for _ in range(rng.randint(1, 3)):
                parts.append(f'WHEN {self.gen_bool(depth - 1)[0]} THEN {self.gen(type_, depth - 1)[0]}')
        if rng.random() < 0.7:
            parts.append(f'ELSE {self.gen(type_, depth - 1)[0]}')
        parts.append('END')
        return (' '.join(parts), ATOM)

    def numeric(self, depth):
        return self.gen_int(depth) if self.rng.random() < 0.6 else self.gen_real(depth)

    def gen_bool(self, depth):
        rng = self.rng
        kinds = ['cmp', 'cmp', 'cmp', 'isnull', 'in', 'between', 'like', 'and', 'or', 'not', 'truth']
        weights = [3, 1, 1, 1, 1, 1, 1, 2, 2, 1, 1]
        if self.subtables and self.group is None:
            kinds += ['insub', 'exists']
            weights += [1, 1]
        if depth <= 0:
            kinds, weights = kinds[:7], weights[:7]
        kind = rng.choices(kinds, weights)[0]
        d = max(depth - 1, 0)
        if kind == 'cmp':
            op = rng.choice(['=', '!=', '<', '<=', '>', '>=', '<>', '=='])
            if rng.random() < 0.3:
                left, right = self.gen_text(d), self.gen_text(0)
            else:
                left, right = self.numeric(d), self.numeric(0)
            return (f'{self.wrap(left, CMP if op in "<=>=" and op not in ("=", "==") else EQ + 1)} {op} '
                    f'{self.wrap(right, CMP + 1 if op in ("<", "<=", ">", ">=") else EQ + 1)}',
                    CMP if op in ('<', '<=', '>', '>=') else EQ)
        if kind == 'isnull':
            type_ = rng.choice(['INT', 'REAL', 'TEXT'])
            return (f'{self.wrap(self.gen(type_, d), EQ + 1)} IS {"NOT " if rng.random() < 0.5 else ""}NULL', EQ)
        if kind == 'in':
            type_ = rng.choice(['INT', 'TEXT', 'INT'])
            items = [self.gen(type_, 0)[0] for _ in range(rng.randint(1, 4))]
            if rng.random() < 0.35:
                items.insert(rng.randrange(len(items) + 1), 'NULL')
            negated = 'NOT ' if rng.random() < 0.5 else ''
            return (f'{self.wrap(self.gen(type_, d), EQ + 1)} {negated}IN ({", ".join(items)})', EQ)
        if kind == 'between':
            negated = 'NOT ' if rng.random() < 0.4 else ''
            if rng.random() < 0.25:
                parts = [self.gen_text(0) for _ in range(3)]
            else:
                parts = [self.numeric(d), self.numeric(0), self.numeric(0)]
            return (f'{self.wrap(parts[0], ADD)} {negated}BETWEEN {self.wrap(parts[1], ADD)} AND '
                    f'{self.wrap(parts[2], ADD)}', EQ)
        if kind == 'like':
            negated = 'NOT ' if rng.random() < 0.3 else ''
            pattern = q(rng.choice(PATTERNS)) if rng.random() < 0.9 else 'NULL'
            return (f'{self.wrap(self.gen_text(d), EQ + 1)} {negated}LIKE {pattern}', EQ)
        if kind == 'and':
            return (f'{self.wrap(self.gen_bool(d), AND)} AND {self.wrap(self.gen_bool(d), AND + 1)}', AND)
        if kind == 'or':
            return (f'{self.wrap(self.gen_bool(d), OR)} OR {self.wrap(self.gen_bool(d), OR + 1)}', OR)
        if kind == 'not':
            return (f'NOT {self.wrap(self.gen_bool(d), NOT)}', NOT)
        if kind == 'truth':
            return self.wrap(self.numeric(d), ATOM), ATOM
        if kind == 'insub':
            table, alias = rng.choice(self.subtables)
            inner_cols = table.cols(alias)
            type_ = rng.choice(['INT', 'TEXT'])
            choices = [c for c in inner_cols if c.type == type_]
            if not choices:
                type_ = 'INT'
                choices = [c for c in inner_cols if c.type == 'INT']
            target = rng.choice(choices).ref
            where = ''
            if rng.random() < 0.6:
                sub = ExprGen(rng, inner_cols + self.cols)
                where = f' WHERE {sub.gen_bool(1)[0]}'
            negated = 'NOT ' if rng.random() < 0.5 else ''
            left = self.gen(type_, 0)
            return (f'{self.wrap(left, EQ + 1)} {negated}IN (SELECT {target} FROM {table.name} {alias}{where})', EQ)
        table, alias = rng.choice(self.subtables)
        sub = ExprGen(rng, table.cols(alias) + self.cols)
        negated = 'NOT ' if rng.random() < 0.4 else ''
        return (f'{negated}EXISTS (SELECT 1 FROM {table.name} {alias} WHERE {sub.gen_bool(1)[0]})',
                NOT if negated else ATOM)

    def scalar_subquery(self, type_):
        rng = self.rng
        table, alias = rng.choice(self.subtables)
        inner_cols = table.cols(alias)
        sub = ExprGen(rng, inner_cols + self.cols)
        agg = ExprGen(rng, inner_cols, group=[])
        value = agg.aggregate(type_)[0]
        where = f' WHERE {sub.gen_bool(1)[0]}' if rng.random() < 0.8 else ''
        return (f'(SELECT {value} FROM {table.name} {alias}{where})', ATOM)


def tag(value):
    if value is None:
        return None
    if type(value) is int:
        return ['I', value]
    if type(value) is float:
        return ['R', repr(value + 0.0)]
    if type(value) is str:
        return ['T', value]
    return ['?', repr(value)]


def run_sqlite(statements):
    connection = sqlite3.connect(':memory:')
    results = []
    for statement in statements:
        try:
            rows = connection.execute(statement).fetchall()
            results.append({'rows': [[tag(v) for v in row] for row in rows]})
        except sqlite3.Error as error:
            results.append({'error': str(error)})
    connection.close()
    return results


# query shapes ------------------------------------------------------------------

def select_items(gen, count, types=('INT', 'REAL', 'TEXT'), depth=2):
    items = []
    for index in range(count):
        type_ = gen.rng.choice(types)
        sql = gen.gen(type_, gen.rng.randint(0, depth))[0]
        alias = f'v{index + 1}' if gen.rng.random() < 0.4 else None
        items.append((sql, alias))
    return items


def render_items(items):
    return ', '.join(sql + (f' AS {alias}' if alias else '') for sql, alias in items)


def order_clause(rng, items, full=False):
    """ORDER BY over result columns; returns (sql, [(index, descending)])."""
    indexes = list(range(len(items)))
    rng.shuffle(indexes)
    chosen = indexes if full else indexes[:rng.randint(1, min(2, len(indexes)))]
    terms, spec = [], []
    for index in chosen:
        sql, alias = items[index]
        descending = rng.random() < 0.4
        style = rng.random()
        constant = sql.lstrip('-').replace('.', '', 1).isdigit()
        if alias and style < 0.5:
            term = alias
        elif style < 0.8 or constant:
            term = str(index + 1)
        else:
            term = sql
        word = ' DESC' if descending else (' ASC' if rng.random() < 0.3 else '')
        terms.append(term + word)
        spec.append([index, descending])
    return ' ORDER BY ' + ', '.join(terms), spec


def shape_simple(rng, tables):
    table = rng.choice(tables)
    alias = rng.choice([None, 'a'])
    gen = ExprGen(rng, table.cols(alias), subtables=[(t, 's') for t in tables])
    items = select_items(gen, rng.randint(1, 4))
    distinct = rng.random() < 0.15
    sql = f'SELECT {"DISTINCT " if distinct else ""}{render_items(items)} FROM {table.name}' + (
        f' {alias}' if alias else '')
    if rng.random() < 0.75:
        sql += f' WHERE {gen.gen_bool(2)[0]}'
    return finish_order(rng, sql, items)


def finish_order(rng, sql, items, allow_limit=True):
    roll = rng.random()
    if allow_limit and roll < 0.25:
        clause, spec = order_clause(rng, items, full=True)
        sql += clause + f' LIMIT {rng.randint(0, 6)}'
        if rng.random() < 0.5:
            sql += f' OFFSET {rng.randint(0, 4)}'
        return sql, spec, True
    if roll < 0.7:
        clause, spec = order_clause(rng, items)
        return sql + clause, spec, False
    return sql, None, False


def shape_aggregate(rng, tables):
    table = rng.choice(tables)
    alias = rng.choice([None, 'a'])
    cols = table.cols(alias)
    gen = ExprGen(rng, cols, group=[])
    items = select_items(gen, rng.randint(1, 4), depth=1)
    sql = f'SELECT {render_items(items)} FROM {table.name}' + (f' {alias}' if alias else '')
    row_gen = ExprGen(rng, cols)
    roll = rng.random()
    if roll < 0.2:
        sql += f' WHERE {rng.choice(["1 = 0", "0", "NULL", "id < -100"])}'
    elif roll < 0.8:
        sql += f' WHERE {row_gen.gen_bool(2)[0]}'
    return sql, None, False


def shape_group(rng, tables, joined=False):
    if joined:
        source, cols, subtables, where = join_source(rng, tables)
    else:
        where = []
        table = rng.choice(tables)
        alias = rng.choice([None, 'g'])
        source = table.name + (f' {alias}' if alias else '')
        cols = table.cols(alias)
        subtables = []
    group_cols = rng.sample([c for c in cols if c.type != 'REAL' or rng.random() < 0.3] or cols,
                            rng.randint(1, 2) if len(cols) > 1 else 1)
    gen = ExprGen(rng, cols, group=group_cols)
    items = [(c.ref, None) for c in group_cols] + select_items(gen, rng.randint(1, 3), depth=1)
    rng.shuffle(items)
    sql = f'SELECT {render_items(items)} FROM {source}'
    if rng.random() < 0.4:
        where.append(ExprGen(rng, cols).gen_bool(1)[0])
    if where:
        sql += ' WHERE ' + ' AND '.join(f'({part})' for part in where)
    sql += ' GROUP BY ' + ', '.join(c.ref for c in group_cols)
    if rng.random() < 0.4:
        having = ExprGen(rng, cols, group=group_cols)
        sql += f' HAVING {having.gen_bool(1)[0]}'
    return finish_order(rng, sql, items)


def join_source(rng, tables):
    count = 2 if len(tables) < 3 or rng.random() < 0.6 else 3
    chosen = [rng.choice(tables) for _ in range(count)]
    aliases = ['a', 'b', 'c'][:count]
    cols = chosen[0].cols(aliases[0])
    source = f'{chosen[0].name} {aliases[0]}'
    where = []
    for table, alias in zip(chosen[1:], aliases[1:]):
        right = table.cols(alias)
        left_key = rng.choice([c for c in cols if c.type == 'INT' and (c.small or rng.random() < 0.2)]
                              or [c for c in cols if c.type == 'INT'])
        right_key = rng.choice([c for c in right if c.small])
        on = f'{left_key.ref} = {right_key.ref}'
        roll = rng.random()
        if roll < 0.25:
            # condition on the left side only: must not remove unmatched left rows of a LEFT JOIN
            on += f' AND {ExprGen(rng, cols).gen_bool(0)[0]}'
        elif roll < 0.45:
            on += f' AND {ExprGen(rng, right).gen_bool(0)[0]}'
        kind = rng.choices(['LEFT JOIN', 'JOIN', 'INNER JOIN', 'LEFT OUTER JOIN', ','], [4, 2, 1, 1, 1])[0]
        if kind == ',':
            source += f', {table.name} {alias}'
            where.append(on)
        else:
            source += f' {kind} {table.name} {alias} ON {on}'
        cols = cols + right
    return source, cols, [(t, 's') for t in tables], where


def shape_join(rng, tables):
    source, cols, subtables, where = join_source(rng, tables)
    gen = ExprGen(rng, cols, subtables=subtables)
    items = select_items(gen, rng.randint(2, 5), depth=1)
    sql = f'SELECT {render_items(items)} FROM {source}'
    roll = rng.random()
    if roll < 0.25:
        nullable = [c for c in cols if not c.ref.startswith('a.')]
        where.append(f'{rng.choice(nullable).ref} IS NULL')
    elif roll < 0.7:
        where.append(gen.gen_bool(1)[0])
    if where:
        sql += ' WHERE ' + ' AND '.join(where if len(where) == 1 else [f'({part})' for part in where])
    return finish_order(rng, sql, items)


def shape_from_subquery(rng, tables):
    table = rng.choice(tables)
    cols = table.cols()
    group_col = rng.choice([c for c in cols if c.type != 'REAL'])
    agg = ExprGen(rng, cols, group=[])
    inner_items = [(group_col.ref, 'key1'), (agg.aggregate('INT')[0], 'cnt'),
                   (agg.aggregate(rng.choice(['INT', 'REAL']))[0], 'val')]
    inner = f'SELECT {render_items(inner_items)} FROM {table.name}'
    if rng.random() < 0.3:
        inner += f' WHERE {ExprGen(rng, cols).gen_bool(1)[0]}'
    inner += f' GROUP BY {group_col.ref}'
    sub_cols = [Col('s.key1', group_col.type), Col('s.cnt', 'INT'), Col('s.val', 'REAL')]
    if rng.random() < 0.5:
        other = rng.choice(tables)
        other_cols = other.cols('o')
        join_key = rng.choice([c for c in other_cols if c.type == group_col.type] or other_cols)
        if join_key.type == group_col.type:
            source = f'({inner}) AS s LEFT JOIN {other.name} o ON o.{join_key.ref.split(".")[1]} = s.key1'
            sub_cols += other_cols
        else:
            source = f'({inner}) s'
    else:
        source = f'({inner}) s'
    gen = ExprGen(rng, sub_cols)
    gen.exact = True
    items = [('s.key1', None)] + select_items(gen, rng.randint(1, 3), types=('INT', 'TEXT'), depth=1)
    sql = f'SELECT {render_items(items)} FROM {source}'
    if rng.random() < 0.6:
        sql += f' WHERE {gen.gen_bool(1)[0]}'
    return finish_order(rng, sql, items)


def shape_correlated(rng, tables):
    table = rng.choice(tables)
    alias = rng.choice(['a', None])
    cols = table.cols(alias if alias else table.name)
    gen = ExprGen(rng, cols, subtables=[(t, 's') for t in tables])
    items = [(rng.choice(cols).ref, None)]
    for index in range(rng.randint(1, 2)):
        items.append((gen.scalar_subquery(rng.choice(['INT', 'REAL', 'TEXT']))[0], f'sub{index + 1}'))
    sql = f'SELECT {render_items(items)} FROM {table.name}' + (f' {alias}' if alias else '')
    if rng.random() < 0.5:
        sql += f' WHERE {gen.gen_bool(1)[0]}'
    return finish_order(rng, sql, items)


def shape_in_subquery(rng, tables):
    table = rng.choice(tables)
    cols = table.cols('a')
    gen = ExprGen(rng, cols, subtables=[(t, 's') for t in tables])
    items = select_items(gen, rng.randint(1, 3), depth=1)
    condition = gen.gen_bool(0)
    while not (' IN (SELECT' in condition[0] or 'EXISTS' in condition[0]):
        condition = gen.gen_bool(0) if rng.random() < 0.5 else (gen.gen_bool(1))
    sql = f'SELECT {render_items(items)} FROM {table.name} a WHERE {condition[0]}'
    return finish_order(rng, sql, items)


def shape_constants(rng, tables):
    gen = ExprGen(rng, [], constants=True)
    items = [(gen.gen(rng.choice(['INT', 'INT', 'REAL', 'TEXT']), 3)[0], None) for _ in range(rng.randint(2, 5))]
    items += [(gen.gen_bool(2)[0], None)]
    return f'SELECT {render_items(items)}', None, False


SHAPES = [(shape_simple, 6), (shape_aggregate, 3), (shape_group, 4), (lambda r, t: shape_group(r, t, True), 2),
          (shape_join, 5), (shape_from_subquery, 2), (shape_correlated, 3), (shape_in_subquery, 3),
          (shape_constants, 2)]


def dml_statements(rng, tables):
    table = rng.choice(tables)
    cols = table.cols()
    gen = ExprGen(rng, cols)
    statements = []
    for _ in range(rng.randint(1, 3)):
        roll = rng.random()
        if roll < 0.45:
            targets = [c for c in table.columns if not c[3]]
            chosen = rng.sample(targets, rng.randint(1, min(2, len(targets))))
            sets = []
            for name, type_, notnull, _ in chosen:
                value_type = rng.choice(['INT', 'REAL']) if type_ == 'REAL' else type_
                value = gen.gen(value_type, rng.randint(0, 2))[0] if rng.random() < 0.9 else 'NULL'
                sets.append(f'{name} = {value}')
            sql = f'UPDATE {table.name} SET {", ".join(sets)}'
            if rng.random() < 0.8:
                sql += f' WHERE {gen.gen_bool(1)[0]}'
        elif roll < 0.75:
            sql = f'DELETE FROM {table.name}'
            if rng.random() < 0.9:
                sql += f' WHERE {gen.gen_bool(1)[0]}'
        else:
            rows = []
            for _ in range(rng.randint(1, 3)):
                row = [rng.choice(range(0, 45)) if rng.random() < 0.9 else None]
                for name, type_, notnull, _ in table.columns[1:]:
                    row.append(None if rng.random() < 0.15 else rand_value(rng, type_, name))
                rows.append(row)
            sql = f'INSERT INTO {table.name} VALUES ' + ', '.join(
                '(' + ', '.join(lit(v) for v in row) + ')' for row in rows)
            if any(row[0] is None for row in rows):
                continue  # PRIMARY KEY NULL handling differs from SQLite; hand-written cases cover it
        statements.append(sql)
    statements.append(f'SELECT * FROM {table.name}')
    return statements


def random_case(rng, index):
    tables = [make_table(rng, name, 1 if position == 0 else 0)
              for position, name in enumerate(rng.sample(TABLE_NAMES, rng.randint(1, 3)))]
    setup = []
    for table in tables:
        setup.append(create_sql(table))
        setup += insert_sqls(rng, table)
    if rng.random() < 0.15:
        statements = dml_statements(rng, tables)
        orders = [None] * len(statements)
        exact = [False] * len(statements)
        kind = 'dml'
    else:
        statements, orders, exact = [], [], []
        shapes = [shape for shape, _ in SHAPES]
        weights = [weight for _, weight in SHAPES]
        probe = sqlite3.connect(':memory:')
        for statement in setup:
            try:
                probe.execute(statement)
            except sqlite3.Error:
                pass
        for _ in range(rng.randint(1, 2)):
            shape = rng.choices(shapes, weights)[0]
            for attempt in range(6):
                sql, spec, full = shape(rng, tables)
                try:
                    if probe.execute(sql).fetchall() or rng.random() < 0.15:
                        break
                except sqlite3.Error:
                    pass
            statements.append(sql)
            orders.append(spec)
            exact.append(full)
        kind = 'query'
    all_statements = setup + statements
    results = run_sqlite(all_statements)
    expected = []
    for position, result in enumerate(results):
        offset = position - len(setup)
        if offset >= 0:
            result['order'] = orders[offset]
            result['exact'] = exact[offset]
        expected.append(result)
    return {'name': f'random-{kind}-{index:03d}', 'mode': 'api', 'statements': all_statements}, expected


# hand-written cases ---------------------------------------------------------

BASE = [
    'CREATE TABLE emp (id INTEGER PRIMARY KEY, name TEXT NOT NULL, dept INTEGER, salary REAL, boss INTEGER)',
    "INSERT INTO emp VALUES (1, 'Ann', 10, 5000.0, NULL), (2, 'Bob', 20, 4000.5, 1), (3, 'Cid', 10, NULL, 1)",
    "INSERT INTO emp (name, id, dept) VALUES ('Dee', 4, NULL), ('Eve', 5, 30)",
    'CREATE TABLE dept (id INTEGER PRIMARY KEY, title TEXT UNIQUE, budget INTEGER)',
    "INSERT INTO dept VALUES (10, 'Sales', 100), (20, 'R&D', NULL), (40, 'Empty', 7)",
]


def ok(rows=None, order=None, exact=False):
    return {'rows': rows if rows is not None else [], 'order': order, 'exact': exact}


def err(message):
    return {'error': message}


I, R, T = (lambda x: ['I', x]), (lambda x: ['R', repr(float(x))]), (lambda x: ['T', x])
HAND = [
    ('null-logic-truth-table',
     ['SELECT NULL AND 0, NULL AND 1, NULL OR 1, NULL OR 0, NOT NULL, 0 AND NULL, 1 OR NULL'], 'sqlite'),
    ('integer-division-truncates', ['SELECT 7 / 2, -7 / 2, 7 / -2, -7 % 3, 7 % -3, 7 / 0, 7 % 0, 7.0 / 2, 1 / 2.0'],
     'sqlite'),
    ('precedence-mix', ["SELECT 2 + 3 * 4, (2 + 3) * 4, 10 - 4 - 3, 2 * 3 % 4, -1 || 'a', 'x' || -2, -2 * -3, "
                        "1 < 2 = 1, NOT 1 = 2, 1 + 2 BETWEEN 2 AND 3"], 'sqlite'),
    ('not-in-with-null', ['SELECT 1 NOT IN (2, NULL), 1 IN (1, NULL), NULL IN (1), 3 NOT IN (1, 2), NULL NOT IN (1)'],
     'sqlite'),
    ('like-wildcards-and-case', ["SELECT 'Apple' LIKE 'a%', 'apple' LIKE 'APP_E', 'a_b' LIKE 'a_b', 'axb' LIKE 'a_b', "
                                 "'ab' LIKE 'a_b', '' LIKE '%', 'x' NOT LIKE '', 'abc' LIKE '%%c', NULL LIKE 'a'"],
     'sqlite'),
    ('case-forms', ["SELECT CASE 2 WHEN 1 THEN 'one' WHEN 2 THEN 'two' END, CASE NULL WHEN NULL THEN 1 ELSE 0 END, "
                    "CASE WHEN NULL THEN 1 WHEN 0 THEN 2 END, CASE WHEN 1 THEN 'x' ELSE 'y' END"], 'sqlite'),
    ('functions-on-null', ['SELECT COALESCE(NULL, NULL, 3), COALESCE(NULL, NULL), ABS(-2.5), ABS(-4), ABS(NULL), '
                           "LENGTH('hello'), LENGTH(''), UPPER('mIx3d'), LOWER(NULL), 'a' || NULL"], 'sqlite'),
    ('aggregates-on-empty-table', BASE + ['DELETE FROM dept',
                                          'SELECT COUNT(*), COUNT(budget), SUM(budget), AVG(budget), MIN(title), '
                                          'MAX(budget) FROM dept'], 'sqlite'),
    ('aggregates-ignore-nulls', BASE + ['SELECT COUNT(*), COUNT(salary), SUM(salary), AVG(dept), MIN(dept), '
                                        'MAX(name), COUNT(DISTINCT dept), SUM(DISTINCT dept) FROM emp'], 'sqlite'),
    ('avg-of-integers-is-real', BASE + ['SELECT AVG(emp.id), SUM(emp.id), AVG(budget) FROM emp, dept WHERE dept.id = 10'],
     'sqlite'),
    ('group-by-null-key', BASE + ['SELECT dept, COUNT(*) FROM emp GROUP BY dept ORDER BY dept'],
     {'order': [[0, False]]}),
    ('having-filters-groups', BASE + ['SELECT dept, COUNT(*) AS c FROM emp GROUP BY dept HAVING COUNT(*) > 1 '
                                      'OR dept IS NULL ORDER BY c DESC, dept'], {'order': [[1, True], [0, False]]}),
    ('order-nulls-first-asc', BASE + ['SELECT name, salary FROM emp ORDER BY salary, name'],
     {'order': [[1, False], [0, False]], 'exact': True}),
    ('order-nulls-last-desc', BASE + ['SELECT name, dept FROM emp ORDER BY dept DESC, name DESC'],
     {'order': [[1, True], [0, True]], 'exact': True}),
    ('order-by-alias-and-position', BASE + ['SELECT name AS who, id * -1 AS neg FROM emp ORDER BY 2, who'],
     {'order': [[1, False]], 'exact': True}),
    ('order-by-alias-shadows-column', BASE + ['SELECT name, -id AS id FROM emp ORDER BY id'],
     {'order': [[1, False]], 'exact': True}),
    ('limit-offset', BASE + ['SELECT id FROM emp ORDER BY id DESC LIMIT 2 OFFSET 1', 'SELECT id FROM emp ORDER BY id '
                             'LIMIT 0', 'SELECT id FROM emp ORDER BY id LIMIT 10 OFFSET 4'],
     {'order': [[0, False]], 'exact': True}),
    ('left-join-keeps-unmatched', BASE + ['SELECT e.name, d.title FROM emp e LEFT JOIN dept d ON e.dept = d.id '
                                          'AND d.budget > 50'], {}),
    ('left-join-left-condition-in-on', BASE + ['SELECT e.name, d.title FROM emp e LEFT JOIN dept d ON e.dept = d.id '
                                               "AND e.name <> 'Ann'"], {}),
    ('left-join-anti-join', BASE + ['SELECT d.title FROM dept d LEFT JOIN emp e ON e.dept = d.id WHERE e.id IS NULL'],
     {}),
    ('self-join-with-aliases', BASE + ['SELECT e.name, b.name FROM emp e JOIN emp b ON e.boss = b.id'], {}),
    ('three-way-join-group', BASE + ['SELECT d.title, COUNT(e.id), COUNT(*) FROM dept d LEFT JOIN emp e '
                                     'ON e.dept = d.id LEFT JOIN emp b ON e.boss = b.id GROUP BY d.title'], {}),
    ('cross-join-comma', BASE + ['SELECT COUNT(*) FROM emp, dept', 'SELECT emp.id, dept.id FROM emp, dept '
                                 'WHERE emp.dept = dept.id'], {}),
    ('select-star-and-qualified-star', BASE + ['SELECT * FROM dept', 'SELECT d.*, e.id FROM dept d JOIN emp e '
                                               'ON e.dept = d.id'], {}),
    ('distinct-treats-nulls-equal', BASE + ['SELECT DISTINCT dept FROM emp', 'SELECT DISTINCT boss, dept > 15 '
                                            'FROM emp'], {}),
    ('scalar-subquery-correlated', BASE + ['SELECT d.title, (SELECT COUNT(*) FROM emp e WHERE e.dept = d.id), '
                                           '(SELECT MAX(e.salary) FROM emp e WHERE e.dept = d.id) FROM dept d'], {}),
    ('scalar-subquery-empty-is-null', BASE + ['SELECT (SELECT id FROM emp WHERE id > 100), '
                                              '(SELECT COUNT(*) FROM emp WHERE id > 100)'], {}),
    ('in-subquery-with-nulls', BASE + ['SELECT id FROM dept WHERE id NOT IN (SELECT dept FROM emp)',
                                       'SELECT id FROM dept WHERE id IN (SELECT dept FROM emp)',
                                       'SELECT id FROM dept WHERE id NOT IN (SELECT dept FROM emp '
                                       'WHERE dept IS NOT NULL)'], {}),
    ('exists-correlated', BASE + ['SELECT d.title FROM dept d WHERE EXISTS (SELECT 1 FROM emp e WHERE e.dept = d.id)',
                                  'SELECT d.title FROM dept d WHERE NOT EXISTS (SELECT 1 FROM emp e '
                                  'WHERE e.dept = d.id)'], {}),
    ('from-subquery', BASE + ['SELECT s.dept, s.total FROM (SELECT dept, SUM(salary) AS total FROM emp '
                              'GROUP BY dept) AS s WHERE s.total IS NOT NULL'], {}),
    ('outer-reference-by-table-name', BASE + ['SELECT name FROM emp WHERE salary > (SELECT AVG(x.salary) FROM emp x '
                                              'WHERE x.dept = emp.dept) - 1000'], {}),
    ('update-with-where', BASE + ['UPDATE emp SET salary = salary * 2, dept = 40 WHERE dept = 10',
                                  'SELECT * FROM emp'], {}),
    ('update-uses-old-values', BASE + ['UPDATE dept SET budget = id, id = budget WHERE budget IS NOT NULL',
                                       'SELECT * FROM dept'], [ok(), ok([[I(100), T('Sales'), I(10)],
                                                                        [I(20), T('R&D'), None],
                                                                        [I(7), T('Empty'), I(40)]])]),
    ('update-unique-checked-on-final-state', BASE + ['UPDATE emp SET id = id + 1', 'SELECT id FROM emp'],
     [ok(), ok([[I(2)], [I(3)], [I(4)], [I(5)], [I(6)]])]),
    ('update-unique-violation-is-atomic', BASE + ['UPDATE emp SET id = 7 WHERE id > 3', 'SELECT id FROM emp'],
     [err('UNIQUE constraint failed: emp.id'), ok([[I(1)], [I(2)], [I(3)], [I(4)], [I(5)]])]),
    ('delete-with-null-condition', BASE + ['DELETE FROM emp WHERE dept > 15', 'SELECT id FROM emp'], {}),
    ('insert-column-list-defaults-null', BASE + ["INSERT INTO dept (title, id) VALUES ('Ops', 50)",
                                                 'SELECT * FROM dept WHERE id = 50'], {}),
    ('insert-real-column-accepts-integer', BASE + ['INSERT INTO emp (id, name, salary) VALUES (9, \'Zoe\', 7)',
                                                   'SELECT salary, salary / 2 FROM emp WHERE id = 9'], {}),
    ('insert-multi-row-unique-atomic', BASE + ["INSERT INTO dept VALUES (60, 'A', 1), (61, 'B', 2), (60, 'C', 3)",
                                               'SELECT COUNT(*) FROM dept'], {}),
    ('insert-unique-text-violation', BASE + ["INSERT INTO dept VALUES (70, 'Sales', 1)"], {}),
    ('insert-unique-allows-many-nulls', BASE + ['INSERT INTO dept VALUES (71, NULL, 1), (72, NULL, 2)',
                                                'SELECT COUNT(*) FROM dept WHERE title IS NULL'], {}),
    ('insert-not-null-violation', BASE + ['INSERT INTO emp (id, dept) VALUES (8, 10)', 'SELECT COUNT(*) FROM emp'],
     {}),
    ('insert-not-null-before-unique', BASE + ["INSERT INTO emp VALUES (6, 'F', 1, 1.0, 1), (1, NULL, 1, 1.0, 1)"],
     [err('NOT NULL constraint failed: emp.name')]),
    ('insert-row-order-unique-first', BASE + ["INSERT INTO emp VALUES (1, 'F', 1, 1.0, 1), (6, NULL, 1, 1.0, 1)"],
     [err('UNIQUE constraint failed: emp.id')]),
    ('primary-key-rejects-null', ['CREATE TABLE p (code TEXT PRIMARY KEY, n INTEGER)',
                                  'INSERT INTO p VALUES (NULL, 1)', "INSERT INTO p VALUES ('a', 1), ('a', 2)",
                                  'SELECT COUNT(*) FROM p'],
     [ok(), err('NOT NULL constraint failed: p.code'), err('UNIQUE constraint failed: p.code'), ok([[I(0)]])]),
    ('type-mismatch-on-insert', ['CREATE TABLE m (a INTEGER, b TEXT, c REAL)', "INSERT INTO m VALUES ('x', 'y', 1.5)",
                                 'INSERT INTO m VALUES (1, 2, 1.5)', "INSERT INTO m VALUES (1.5, 'y', 1.5)",
                                 "INSERT INTO m VALUES (1, 'y', 'z')", "INSERT INTO m VALUES (1, 'y', 2)",
                                 'SELECT * FROM m'],
     [ok(), err('cannot store TEXT value in INTEGER column m.a'), err('cannot store INTEGER value in TEXT column m.b'),
      err('cannot store REAL value in INTEGER column m.a'), err('cannot store TEXT value in REAL column m.c'), ok(),
      ok([[I(1), T('y'), R(2.0)]])]),
    ('error-no-such-table', ['SELECT * FROM nowhere', 'INSERT INTO nowhere VALUES (1)', 'DROP TABLE nowhere'],
     [err('no such table: nowhere')] * 3),
    ('error-table-exists', BASE + ['CREATE TABLE EMP (x INTEGER)'], [err('table EMP already exists')]),
    ('error-no-such-column-even-without-rows', ['CREATE TABLE e (a INTEGER)', 'SELECT b FROM e',
                                                'SELECT e.b FROM e', 'SELECT a FROM e WHERE zz = 1',
                                                'UPDATE e SET q = 1', 'DELETE FROM e WHERE q = 1'],
     [ok(), err('no such column: b'), err('no such column: e.b'), err('no such column: zz'), err('no such column: q'),
      err('no such column: q')]),
    ('error-ambiguous-column', BASE + ['SELECT id FROM emp, dept', 'SELECT name FROM emp e JOIN emp f ON e.id = f.id'],
     [err('ambiguous column name: id'), err('ambiguous column name: name')]),
    ('error-alias-hides-table-name', BASE + ['SELECT emp.id FROM emp e'], [err('no such column: emp.id')]),
    ('error-insert-value-counts', BASE + ['INSERT INTO dept VALUES (1, \'x\')', 'INSERT INTO dept (id, title) VALUES '
                                          '(1)', 'INSERT INTO dept (id, nope) VALUES (1, 2)'],
     [err('table dept has 3 columns but 2 values were supplied'), err('1 values for 2 columns'),
      err('table dept has no column named nope')]),
    ('error-functions', ['SELECT nosuch(1)', 'SELECT ABS(1, 2)', 'SELECT COALESCE(1)', 'SELECT length()'],
     [err('no such function: nosuch'), err('wrong number of arguments to function ABS()'),
      err('wrong number of arguments to function COALESCE()'), err('wrong number of arguments to function length()')]),
    ('error-aggregate-in-where', BASE + ['SELECT id FROM emp WHERE count(*) > 1'],
     [err('misuse of aggregate: count()')]),
    ('error-subquery-columns', BASE + ['SELECT (SELECT id, name FROM emp)'],
     [err('sub-select returns 2 columns - expected 1')]),
    ('error-create-table-rules', ['CREATE TABLE d (a INTEGER, A TEXT)', 'CREATE TABLE p (a INTEGER PRIMARY KEY, '
                                  'b INTEGER PRIMARY KEY)', 'SELECT * FROM d'],
     [err('duplicate column name: A'), err('table p has more than one primary key'), err('no such table: d')]),
    ('error-order-by-position', BASE + ['SELECT id, name FROM emp ORDER BY 1, 3', 'SELECT id FROM emp ORDER BY 0'],
     'sqlite'),
    ('drop-table-then-recreate', BASE + ['DROP TABLE dept', 'CREATE TABLE dept (x TEXT)', 'SELECT * FROM dept'],
     [ok(), ok(), ok()]),
    ('case-insensitive-names', BASE + ['select E.NAME from EMP e where E.Id = 2', 'SeLeCt CoUnT(*) FrOm DePt'], {}),
    ('string-escapes-and-comments', ["SELECT 'it''s', 'a;b' -- trailing comment\n, LENGTH('''')"], 'sqlite'),
]
SYNTAX = ['SELECT FROM emp', 'SELECT 1 +', "SELECT 'open", 'CREATE TABLE (a INTEGER)', 'SELECT * FROM emp WHERE',
          'INSERT INTO emp VALUES', 'SELECT 1 2 3', 'UPDATE emp id = 1', 'CREATE TABLE z (a BLOB)',
          'SELECT a FROM emp ORDER', 'SELECT 1; SELECT 2']


def hand_cases():
    cases, expected = [], {}
    for name, statements, spec in HAND:
        reference = run_sqlite(statements)
        if isinstance(spec, list):
            results = [ok() for _ in range(len(statements) - len(spec))] + spec
            # the setup part must agree with SQLite
            for got, want in zip(reference, results[:len(statements) - len(spec)]):
                assert got == {'rows': []}, (name, got)
        else:
            results = []
            for statement, result in zip(statements, reference):
                if 'rows' in result and statement.upper().startswith('SELECT') and isinstance(spec, dict):
                    result = {'rows': result['rows'], 'order': spec.get('order'), 'exact': spec.get('exact', False)}
                elif 'rows' in result:
                    result = {'rows': result['rows'], 'order': None, 'exact': False}
                results.append(result)
        cases.append({'name': name, 'mode': 'api', 'statements': statements})
        expected[name] = results
    for index, sql in enumerate(SYNTAX):
        name = f'syntax-error-{index + 1:02d}'
        cases.append({'name': name, 'mode': 'api', 'statements': BASE + [sql]})
        expected[name] = [ok() for _ in BASE] + [{'error_prefix': 'syntax error'}]
    return cases, expected


def format_cli(value):
    if value is None:
        return ''
    if value[0] == 'R':
        return value[1]
    return str(value[1])


def cli_case(rng, index):
    tables = [make_table(rng, name, 2) for name in rng.sample(TABLE_NAMES, 2)]
    lines = ['-- generated script; statements end with semicolons']
    statements = []
    for table in tables:
        statements.append(create_sql(table))
        statements += insert_sqls(rng, table)
    query_statements = []
    for _ in range(rng.randint(2, 4)):
        shape = rng.choice([shape_simple, shape_group, shape_join])
        sql = shape(rng, tables)[0]
        query_statements.append(sql.split(' ORDER BY ')[0])
    script_statements = list(statements)
    for sql in query_statements:
        probe = run_sqlite(statements + [sql + ' LIMIT 0'])[-1]
        if 'error' in probe:
            continue
        connection = sqlite3.connect(':memory:')
        for statement in statements:
            connection.execute(statement)
        columns = len(connection.execute(sql).description)
        connection.close()
        script_statements.append(sql + ' ORDER BY ' + ', '.join(str(i + 1) for i in range(columns)))
    position = rng.randrange(len(statements), len(script_statements) + 1)
    script_statements.insert(position, rng.choice(['SELECT nope FROM ' + tables[0].name,
                                                   f"SELECT 'x;y' FROM {tables[0].name} WHERE nope = 1",
                                                   'SELECT * FROM missing_table']))
    text = '\n'.join(lines) + '\n'
    for sql in script_statements:
        text += sql + (';\n' if rng.random() < 0.7 else ' ;\n\n')
    results = run_sqlite(script_statements)
    output = []
    status = 0
    for statement, result in zip(script_statements, results):
        if 'error' in result:
            output.append(f'Error: {result["error"]}')
            status = 1
        else:
            for row in result['rows']:
                output.append('|'.join(format_cli(value) for value in row))
    return {'name': f'cli-script-{index:02d}', 'mode': 'cli', 'script': text}, {
        'stdout': ''.join(line + '\n' for line in output), 'exit': status}


def build(rng):
    cases, expected = hand_cases()
    for index in range(200):
        case, result = random_case(rng, index)
        cases.append(case)
        expected[case['name']] = result
    for index in range(8):
        case, result = cli_case(rng, index)
        cases.append(case)
        expected[case['name']] = result
    return cases, expected, {}


# comparison -------------------------------------------------------------------

def _canon(row):
    return json.dumps(row, sort_keys=True)


def compare(case, observation, expected):
    if not isinstance(observation, dict):
        return 'malformed: observation is not an object'
    if observation.get('banned'):
        return 'forbidden module: a banned module was imported'
    if case['mode'] == 'cli':
        if observation.get('crash'):
            return f'crash: {observation["crash"]}'[:300]
        if observation.get('stdout') != expected['stdout']:
            return 'cli output: printed output differs from the specification'
        if observation.get('exit') != expected['exit']:
            return 'cli exit status: wrong exit status'
        return None
    results = observation.get('results')
    if not isinstance(results, list) or len(results) != len(expected):
        return 'malformed: wrong number of statement results'
    for position, (got, want) in enumerate(zip(results, expected)):
        where = f'statement {position + 1}'
        if not isinstance(got, dict):
            return f'malformed: {where}'
        if 'crash' in got:
            return f'crash: {where} raised {got["crash"]}'[:300]
        if 'error' in want or 'error_prefix' in want:
            if 'error' not in got:
                return f'missing error: {where} should raise SQLError'
            if 'error' in want and got['error'] != want['error']:
                return f'wrong error message: {where} got {got["error"]!r}'
            if 'error_prefix' in want and not str(got['error']).startswith(want['error_prefix']):
                return f'wrong error message: {where} got {got["error"]!r}'
            continue
        if 'error' in got:
            return f'unexpected error: {where} raised SQLError {got["error"]!r}'
        rows, wanted = got.get('rows'), want['rows']
        if not isinstance(rows, list):
            return f'malformed: {where}'
        if len(rows) != len(wanted):
            return f'wrong row count: {where} returned {len(rows)} rows'
        if want.get('exact'):
            if rows != wanted:
                return f'wrong rows: {where} (ordered comparison)'
            continue
        if sorted(map(_canon, rows)) != sorted(map(_canon, wanted)):
            return f'wrong rows: {where} (compared as a multiset)'
        order = want.get('order')
        if order:
            keys = [[row[i] for i, _ in order] for row in rows]
            wanted_keys = [[row[i] for i, _ in order] for row in wanted]
            if keys != wanted_keys:
                return f'wrong order: {where} rows are not sorted as required'
    return None
