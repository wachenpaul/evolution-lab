"""Evaluation of bound expressions and execution of SELECT plans.

``ctx`` is a tuple of rows, outermost query first and the current row last; a bound column
``(depth, index)`` reads ``ctx[-1 - depth][index]``.
"""
from __future__ import annotations

from . import nodes as n
from . import values as v
from .planner import JoinSource, SelectPlan, SubquerySource, TableSource


def evaluate(expr, ctx: tuple, group=None):
    kind = type(expr)
    if kind is n.Literal:
        return expr.value
    if kind is n.Column:
        return ctx[-1 - expr.depth][expr.index]
    if kind is n.Binary:
        op = expr.op
        if op == 'AND':
            left = v.truth(evaluate(expr.left, ctx, group))
            if left is False:
                return 0
            right = v.truth(evaluate(expr.right, ctx, group))
            if right is False:
                return 0
            return None if left is None or right is None else 1
        if op == 'OR':
            left = v.truth(evaluate(expr.left, ctx, group))
            if left is True:
                return 1
            right = v.truth(evaluate(expr.right, ctx, group))
            if right is True:
                return 1
            return None if left is None or right is None else 0
        left = evaluate(expr.left, ctx, group)
        right = evaluate(expr.right, ctx, group)
        if op == '||':
            return v.concat(left, right)
        if op in ('+', '-', '*', '/', '%'):
            return v.arithmetic(op, left, right)
        return v.comparison(op, left, right)
    if kind is n.Unary:
        value = evaluate(expr.operand, ctx, group)
        if expr.op == 'NOT':
            flag = v.truth(value)
            return None if flag is None else int(not flag)
        if value is None:
            return None
        value = v.to_number(value)
        return -value if expr.op == '-' else value
    if kind is n.IsNull:
        is_null = evaluate(expr.operand, ctx, group) is None
        return int(is_null != expr.negated)
    if kind is n.InList:
        value = evaluate(expr.operand, ctx, group)
        return _negate(_member(value, (evaluate(item, ctx, group) for item in expr.items)), expr.negated)
    if kind is n.InSelect:
        value = evaluate(expr.operand, ctx, group)
        rows = run_select(expr.plan, ctx)
        return _negate(_member(value, (row[0] for row in rows)), expr.negated)
    if kind is n.Exists:
        return int(bool(run_select(expr.plan, ctx)) != expr.negated)
    if kind is n.ScalarSubquery:
        rows = run_select(expr.plan, ctx)
        return rows[0][0] if rows else None
    if kind is n.Between:
        value = evaluate(expr.operand, ctx, group)
        low = v.truth(v.comparison('>=', value, evaluate(expr.low, ctx, group)))
        high = v.truth(v.comparison('<=', value, evaluate(expr.high, ctx, group)))
        if low is False or high is False:
            result = 0
        elif low is None or high is None:
            result = None
        else:
            result = 1
        return _negate(result, expr.negated)
    if kind is n.Like:
        value = evaluate(expr.operand, ctx, group)
        pattern = evaluate(expr.pattern, ctx, group)
        if value is None or pattern is None:
            return None
        return int(v.like(value, pattern) != expr.negated)
    if kind is n.Case:
        if expr.operand is not None:
            subject = evaluate(expr.operand, ctx, group)
            for value, result in expr.whens:
                if v.comparison('=', subject, evaluate(value, ctx, group)) == 1:
                    return evaluate(result, ctx, group)
        else:
            for condition, result in expr.whens:
                if v.truth(evaluate(condition, ctx, group)) is True:
                    return evaluate(result, ctx, group)
        return None if expr.default is None else evaluate(expr.default, ctx, group)
    if kind is n.Func:
        return _call(expr, ctx, group)
    raise AssertionError(f'cannot evaluate {expr!r}')


def _member(value, candidates):
    candidates = list(candidates)
    if not candidates:
        return 0
    if value is None:
        return None
    saw_null = False
    for candidate in candidates:
        if candidate is None:
            saw_null = True
        elif v.compare(value, candidate) == 0:
            return 1
    return None if saw_null else 0


def _negate(result, negated):
    if result is None or not negated:
        return result
    return 1 - result


def _call(expr: n.Func, ctx, group):
    name = expr.name.upper()
    if name == 'COUNT' and expr.star:
        return len(group)
    if name in ('COUNT', 'SUM', 'AVG', 'MIN', 'MAX'):
        outer = ctx[:-1]
        values = [evaluate(expr.args[0], outer + (row,)) for row in group]
        values = [value for value in values if value is not None]
        if expr.distinct:
            unique = []
            seen = set()
            for value in values:
                if value not in seen:
                    seen.add(value)
                    unique.append(value)
            values = unique
        if name == 'COUNT':
            return len(values)
        if not values:
            return None
        if name in ('MIN', 'MAX'):
            best = values[0]
            for value in values[1:]:
                order = v.compare(value, best)
                if (order < 0) if name == 'MIN' else (order > 0):
                    best = value
            return best
        numbers = [v.to_number(value) for value in values]
        if name == 'AVG':
            return float(sum(numbers)) / len(numbers) if all(type(x) is int for x in numbers) \
                else sum(float(x) for x in numbers) / len(numbers)
        if all(type(x) is int for x in numbers):
            return sum(numbers)
        return sum(float(x) for x in numbers)
    args = [evaluate(arg, ctx, group) for arg in expr.args]
    if name == 'COALESCE':
        return next((arg for arg in args if arg is not None), None)
    value = args[0]
    if value is None:
        return None
    if name == 'ABS':
        return abs(v.to_number(value))
    if name == 'LENGTH':
        return len(v.to_text(value))
    if name == 'UPPER':
        return v.ascii_upper(v.to_text(value))
    if name == 'LOWER':
        return v.ascii_lower(v.to_text(value))
    raise AssertionError(name)


# FROM ------------------------------------------------------------------------

def source_rows(source, ctx) -> list[tuple]:
    if isinstance(source, TableSource):
        return [tuple(row) for row in source.table.rows]
    if isinstance(source, SubquerySource):
        return run_select(source.plan, ())
    assert isinstance(source, JoinSource)
    left_rows = source_rows(source.left, ctx)
    on = source.on
    if source.kind == 'LEFT' and on is not None:
        # optimisation: conjuncts that only read the left input filter it before the join
        kept = []
        for conjunct in _conjuncts(on):
            if _max_index(conjunct) < source.left.width:
                left_rows = [row for row in left_rows if v.truth(evaluate(conjunct, ctx + (row,))) is True]
            else:
                kept.append(conjunct)
        on = None
        for conjunct in kept:
            on = conjunct if on is None else n.Binary('AND', on, conjunct)
    right_rows = source_rows(source.right, ctx)
    padding = (None,) * source.right.width
    result = []
    for left in left_rows:
        matched = False
        for right in right_rows:
            row = left + right
            if on is None or v.truth(evaluate(on, ctx + (row,))) is True:
                result.append(row)
                matched = True
        if source.kind == 'LEFT' and not matched:
            result.append(left + padding)
    return result


def _conjuncts(expr):
    if isinstance(expr, n.Binary) and expr.op == 'AND':
        return _conjuncts(expr.left) + _conjuncts(expr.right)
    return [expr]


def _max_index(expr):
    from .planner import children
    if isinstance(expr, n.Column):
        return expr.index if expr.depth == 0 else -1
    if isinstance(expr, (n.InSelect, n.Exists, n.ScalarSubquery)):
        return 10 ** 9
    return max([_max_index(child) for child in children(expr)], default=-1)


# SELECT ----------------------------------------------------------------------

def run_select(plan: SelectPlan, ctx: tuple) -> list[tuple]:
    node = plan.node
    rows = source_rows(plan.source, ctx) if plan.source is not None else [()]
    if node.where is not None:
        rows = [row for row in rows if v.truth(evaluate(node.where, ctx + (row,))) is True]
    produced = []  # (output row, order keys)
    if plan.aggregate:
        groups: dict = {}
        if node.group_by:
            for row in rows:
                key = tuple(_group_key(evaluate(expr, ctx + (row,))) for expr in node.group_by)
                groups.setdefault(key, []).append(row)
        else:
            groups[()] = rows
        empty = (None,) * len(plan.scope.entries)
        for members in groups.values():
            current = ctx + (members[0] if members else empty,)
            if node.having is not None and v.truth(evaluate(node.having, current, members)) is not True:
                continue
            output = tuple(evaluate(expr, current, members) for expr in plan.items)
            produced.append((output, _order_keys(plan, output, current, members)))
    else:
        for row in rows:
            current = ctx + (row,)
            output = tuple(evaluate(expr, current) for expr in plan.items)
            produced.append((output, _order_keys(plan, output, current, None)))
    if node.distinct:
        seen, unique = set(), []
        for output, keys in produced:
            marker = tuple(_group_key(value) for value in output)
            if marker not in seen:
                seen.add(marker)
                unique.append((output, keys))
        produced = unique
    if plan.order:
        for position in range(len(plan.order) - 1, -1, -1):
            descending = plan.order[position][1]
            produced.sort(key=lambda entry: v.sort_key(entry[1][position]), reverse=descending)
    result = [output for output, _ in produced]
    if node.limit is not None or node.offset is not None:
        start = node.offset or 0
        result = result[start:] if node.limit is None else result[start:start + node.limit]
    return result


def _order_keys(plan, output, current, members):
    keys = []
    for expr, _ in plan.order:
        if isinstance(expr, n.OutputRef):
            keys.append(output[expr.position])
        else:
            keys.append(evaluate(expr, current, members))
    return keys


def _group_key(value):
    """Grouping/DISTINCT identity: NULLs equal each other, 1 equals 1.0, text is exact."""
    if value is None:
        return ('null',)
    if v.is_number(value):
        return ('num', value)
    return ('text', value)
