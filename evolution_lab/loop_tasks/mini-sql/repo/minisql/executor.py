"""Toy executor: scans one table, filters, projects and sorts. No NULL logic, no joins, no aggregates."""
from __future__ import annotations

import operator

from . import nodes as n
from .errors import SQLError

OPS = {'+': operator.add, '-': operator.sub, '*': operator.mul, '/': operator.truediv,
       '=': operator.eq, '!=': operator.ne, '<': operator.lt, '<=': operator.le, '>': operator.gt,
       '>=': operator.ge}


def evaluate(expr, row: dict):
    if isinstance(expr, n.Literal):
        return expr.value
    if isinstance(expr, n.Column):
        key = expr.name.lower()
        if key not in row:
            raise SQLError(f'no such column: {expr.name}')
        return row[key]
    if isinstance(expr, n.Binary):
        left, right = evaluate(expr.left, row), evaluate(expr.right, row)
        if expr.op == 'AND':
            return int(bool(left) and bool(right))
        if expr.op == 'OR':
            return int(bool(left) or bool(right))
        if left is None or right is None:
            return None
        result = OPS[expr.op](left, right)
        return int(result) if isinstance(result, bool) else result
    raise SQLError(f'cannot evaluate {type(expr).__name__}')


def run_select(database, stmt: n.Select) -> list[tuple]:
    if stmt.table is None:
        rows = [{}]
        columns = []
    else:
        table = database.table(stmt.table)
        columns = [column.name.lower() for column in table.columns]
        rows = [dict(zip(columns, row)) for row in table.rows]
    if stmt.where is not None:
        rows = [row for row in rows if evaluate(stmt.where, row)]
    for expr, descending in reversed(stmt.order_by):
        rows.sort(key=lambda row: evaluate(expr, row), reverse=descending)
    result = []
    for row in rows:
        values = []
        for item in stmt.items:
            if item.expr is None:
                values.extend(row[column] for column in columns)
            else:
                values.append(evaluate(item.expr, row))
        result.append(tuple(values))
    return result
