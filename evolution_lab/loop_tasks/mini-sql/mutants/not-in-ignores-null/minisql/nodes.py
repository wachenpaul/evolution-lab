"""Syntax tree of the minisql dialect."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


class Expr:
    pass


@dataclass(eq=False)
class Literal(Expr):
    value: object


@dataclass(eq=False)
class Column(Expr):
    table: Optional[str]
    name: str
    depth: int = -1      # filled in by the planner: 0 = current query, 1 = enclosing query, ...
    index: int = -1


@dataclass(eq=False)
class Unary(Expr):
    op: str              # '-', '+', 'NOT'
    operand: Expr


@dataclass(eq=False)
class Binary(Expr):
    op: str              # '+', '-', '*', '/', '%', '||', '=', '!=', '<', '<=', '>', '>=', 'AND', 'OR'
    left: Expr
    right: Expr


@dataclass(eq=False)
class IsNull(Expr):
    operand: Expr
    negated: bool


@dataclass(eq=False)
class InList(Expr):
    operand: Expr
    items: list
    negated: bool


@dataclass(eq=False)
class InSelect(Expr):
    operand: Expr
    select: 'Select'
    negated: bool


@dataclass(eq=False)
class Exists(Expr):
    select: 'Select'
    negated: bool = False


@dataclass(eq=False)
class Between(Expr):
    operand: Expr
    low: Expr
    high: Expr
    negated: bool


@dataclass(eq=False)
class Like(Expr):
    operand: Expr
    pattern: Expr
    negated: bool


@dataclass(eq=False)
class Case(Expr):
    operand: Optional[Expr]
    whens: list          # [(condition_or_value, result)]
    default: Optional[Expr]


@dataclass(eq=False)
class Func(Expr):
    name: str            # as written
    args: list
    star: bool = False
    distinct: bool = False


@dataclass(eq=False)
class ScalarSubquery(Expr):
    select: 'Select'


@dataclass(eq=False)
class OutputRef(Expr):
    """ORDER BY term that refers to a result column (by alias or position)."""
    position: int


# FROM clause ---------------------------------------------------------------

@dataclass(eq=False)
class TableRef:
    name: str
    alias: Optional[str]


@dataclass(eq=False)
class SubqueryRef:
    select: 'Select'
    alias: str


@dataclass(eq=False)
class Join:
    left: object
    right: object
    kind: str            # 'INNER', 'LEFT', 'CROSS'
    on: Optional[Expr]


# Statements ----------------------------------------------------------------

@dataclass(eq=False)
class SelectItem:
    expr: Optional[Expr]          # None for '*' / 't.*'
    alias: Optional[str] = None
    star_table: Optional[str] = None
    star: bool = False


@dataclass(eq=False)
class OrderTerm:
    expr: Expr
    descending: bool


@dataclass(eq=False)
class Select:
    items: list
    distinct: bool = False
    source: object = None
    where: Optional[Expr] = None
    group_by: list = field(default_factory=list)
    having: Optional[Expr] = None
    order_by: list = field(default_factory=list)
    limit: Optional[int] = None
    offset: Optional[int] = None


@dataclass(eq=False)
class ColumnDef:
    name: str
    type: str            # 'INTEGER', 'REAL', 'TEXT'
    not_null: bool = False
    primary_key: bool = False
    unique: bool = False


@dataclass(eq=False)
class CreateTable:
    name: str
    columns: list


@dataclass(eq=False)
class DropTable:
    name: str


@dataclass(eq=False)
class Insert:
    table: str
    columns: Optional[list]
    rows: list


@dataclass(eq=False)
class Update:
    table: str
    assignments: list    # [(column name, expr)]
    where: Optional[Expr]


@dataclass(eq=False)
class Delete:
    table: str
    where: Optional[Expr]
