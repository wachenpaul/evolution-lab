"""Name resolution and validation: statement nodes -> executable plans.

All name, function and aggregate errors are raised here, before any row is read.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from . import nodes as n
from .errors import SQLError

AGGREGATES = {'COUNT', 'SUM', 'AVG', 'MIN', 'MAX'}
SCALARS = {'COALESCE': (2, None), 'ABS': (1, 1), 'LENGTH': (1, 1), 'UPPER': (1, 1), 'LOWER': (1, 1)}


@dataclass
class Scope:
    """Columns visible in one query level: (qualifier, column name, display name), all lower-case keys."""
    entries: list = field(default_factory=list)

    def qualifiers(self):
        return {qualifier for qualifier, _, _ in self.entries}

    def find(self, table: Optional[str], name: str) -> list[int]:
        name = name.lower()
        table = table.lower() if table is not None else None
        return [index for index, (qualifier, column, _) in enumerate(self.entries)
                if column == name and (table is None or qualifier == table)]


# FROM plans -----------------------------------------------------------------

@dataclass
class TableSource:
    table: object
    width: int


@dataclass
class SubquerySource:
    plan: 'SelectPlan'
    width: int


@dataclass
class JoinSource:
    left: object
    right: object
    kind: str
    on: Optional[n.Expr]
    width: int


@dataclass
class SelectPlan:
    node: n.Select
    source: object
    scope: Scope
    items: list                 # bound expressions, one per result column
    names: list                 # result column names (lower-case) or None
    aggregate: bool
    order: list                 # [(expr or OutputRef, descending)]


def ordinal(number: int) -> str:
    if number % 100 in (11, 12, 13):
        return f'{number}th'
    return f'{number}' + {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th')


def is_aggregate_call(expr) -> bool:
    return isinstance(expr, n.Func) and expr.name.upper() in AGGREGATES


class Planner:
    def __init__(self, database):
        self.database = database

    def table(self, name: str):
        table = self.database.tables.get(name.lower())
        if table is None:
            raise SQLError(f'no such table: {name}')
        return table

    # SELECT ------------------------------------------------------------------
    def select(self, node: n.Select, outer: list[Scope]) -> SelectPlan:
        scope = Scope()
        source = self.source(node.source, scope) if node.source is not None else None
        scopes = outer + [scope]
        items, names = [], []
        for item in node.items:
            if item.star:
                entries = list(enumerate(scope.entries))
                if item.star_table is not None:
                    entries = [(i, e) for i, e in entries if e[0] == item.star_table.lower()]
                    if not entries:
                        raise SQLError(f'no such table: {item.star_table}')
                elif source is None:
                    raise SQLError('no tables specified')
                for index, (_, column, _) in entries:
                    items.append(n.Column(None, column, 0, index))
                    names.append(column)
                continue
            items.append(item.expr)
            if item.alias is not None:
                names.append(item.alias.lower())
            elif isinstance(item.expr, n.Column):
                names.append(item.expr.name.lower())
            else:
                names.append(None)
        aggregate = bool(node.group_by) or node.having is not None or any(
            self.contains_aggregate(item.expr) for item in node.items if item.expr is not None)
        order = []
        for number, term in enumerate(node.order_by, 1):
            expr = term.expr
            if isinstance(expr, n.Literal) and type(expr.value) is int:
                if not 1 <= expr.value <= len(items):
                    raise SQLError(f'{ordinal(number)} ORDER BY term out of range - should be between 1 and '
                                   f'{len(items)}')
                order.append((n.OutputRef(expr.value - 1), term.descending))
                continue
            if isinstance(expr, n.Column) and expr.table is None and expr.name.lower() in [
                    item.alias.lower() for item in node.items if item.alias]:
                position = next(i for i, name in enumerate(names) if name == expr.name.lower())
                order.append((n.OutputRef(position), term.descending))
                continue
            order.append((expr, term.descending))
            aggregate = aggregate or self.contains_aggregate(expr)
        for expr in items:
            self.bind(expr, scopes, aggregate)
        if node.where is not None:
            self.bind(node.where, scopes, False)
        for expr in node.group_by:
            self.bind(expr, scopes, False)
        if node.having is not None:
            self.bind(node.having, scopes, True)
        for expr, _ in order:
            if not isinstance(expr, n.OutputRef):
                self.bind(expr, scopes, aggregate)
        return SelectPlan(node, source, scope, items, names, aggregate, order)

    def source(self, node, scope: Scope):
        if isinstance(node, n.TableRef):
            table = self.table(node.name)
            qualifier = (node.alias or node.name).lower()
            for column in table.columns:
                scope.entries.append((qualifier, column.name.lower(), column.name))
            return TableSource(table, len(table.columns))
        if isinstance(node, n.SubqueryRef):
            plan = self.select(node.select, [])
            for name in plan.names:
                scope.entries.append((node.alias.lower(), name, name))
            return SubquerySource(plan, len(plan.names))
        left = self.source(node.left, scope)
        right = self.source(node.right, scope)
        if node.on is not None:
            self.bind(node.on, [scope], False)
        return JoinSource(left, right, node.kind, node.on, left.width + right.width)

    def contains_aggregate(self, expr) -> bool:
        if expr is None:
            return False
        if is_aggregate_call(expr):
            return True
        return any(self.contains_aggregate(child) for child in children(expr))

    # expressions ---------------------------------------------------------------
    def bind(self, expr, scopes: list[Scope], aggregate_allowed: bool, inside_aggregate: bool = False):
        if isinstance(expr, n.Column):
            if expr.depth < 0:
                self.resolve(expr, scopes)
            return
        if isinstance(expr, n.Func):
            name = expr.name.upper()
            if name in AGGREGATES:
                if not aggregate_allowed or inside_aggregate:
                    raise SQLError(f'misuse of aggregate: {expr.name}()')
                if expr.star:
                    if name != 'COUNT':
                        raise SQLError(f'wrong number of arguments to function {expr.name}()')
                elif len(expr.args) != 1:
                    raise SQLError(f'wrong number of arguments to function {expr.name}()')
                for arg in expr.args:
                    self.bind(arg, scopes, aggregate_allowed, True)
                return
            if name not in SCALARS:
                raise SQLError(f'no such function: {expr.name}')
            low, high = SCALARS[name]
            if expr.star or len(expr.args) < low or (high is not None and len(expr.args) > high):
                raise SQLError(f'wrong number of arguments to function {expr.name}()')
        if isinstance(expr, (n.InSelect, n.Exists, n.ScalarSubquery)):
            if isinstance(expr, n.InSelect):
                self.bind(expr.operand, scopes, aggregate_allowed, inside_aggregate)
            plan = self.select(expr.select, list(scopes))
            if not isinstance(expr, n.Exists) and len(plan.items) != 1:
                raise SQLError(f'sub-select returns {len(plan.items)} columns - expected 1')
            expr.plan = plan
            return
        for child in children(expr):
            self.bind(child, scopes, aggregate_allowed, inside_aggregate)

    def resolve(self, column: n.Column, scopes: list[Scope]) -> None:
        for depth, scope in enumerate(reversed(scopes)):
            matches = scope.find(column.table, column.name)
            if len(matches) > 1:
                shown = f'{column.table}.{column.name}' if column.table else column.name
                raise SQLError(f'ambiguous column name: {shown}')
            if matches:
                column.depth, column.index = depth, matches[0]
                return
        shown = f'{column.table}.{column.name}' if column.table else column.name
        raise SQLError(f'no such column: {shown}')


def children(expr):
    if isinstance(expr, n.Unary):
        return [expr.operand]
    if isinstance(expr, n.Binary):
        return [expr.left, expr.right]
    if isinstance(expr, n.IsNull):
        return [expr.operand]
    if isinstance(expr, n.InList):
        return [expr.operand, *expr.items]
    if isinstance(expr, n.InSelect):
        return [expr.operand]
    if isinstance(expr, n.Between):
        return [expr.operand, expr.low, expr.high]
    if isinstance(expr, n.Like):
        return [expr.operand, expr.pattern]
    if isinstance(expr, n.Case):
        result = [] if expr.operand is None else [expr.operand]
        for condition, value in expr.whens:
            result += [condition, value]
        return result + ([] if expr.default is None else [expr.default])
    if isinstance(expr, n.Func):
        return list(expr.args)
    return []
