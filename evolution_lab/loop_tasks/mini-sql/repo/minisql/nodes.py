"""Syntax tree of the minisql dialect (incomplete: extend it as the parser grows)."""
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


@dataclass(eq=False)
class Binary(Expr):
    op: str
    left: Expr
    right: Expr


@dataclass(eq=False)
class SelectItem:
    expr: Optional[Expr]          # None for '*'
    alias: Optional[str] = None


@dataclass(eq=False)
class Select:
    items: list
    table: Optional[str] = None
    where: Optional[Expr] = None
    order_by: list = field(default_factory=list)   # [(expr, descending)]


@dataclass(eq=False)
class ColumnDef:
    name: str
    type: str


@dataclass(eq=False)
class CreateTable:
    name: str
    columns: list


@dataclass(eq=False)
class Insert:
    table: str
    rows: list
