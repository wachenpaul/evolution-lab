"""Syntax tree of Pebble. ``line`` fields hold the line used in error messages."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(eq=False)
class Const:
    value: object


@dataclass(eq=False)
class Name:
    name: str
    line: int


@dataclass(eq=False)
class ListLit:
    items: list


@dataclass(eq=False)
class MapLit:
    pairs: list          # [(key expr, value expr, line of ':')]


@dataclass(eq=False)
class FnExpr:
    params: list
    body: 'Block'
    name: Optional[str] = None


@dataclass(eq=False)
class Binary:
    op: str              # + - * / % == != < <= > >=
    left: object
    right: object
    line: int            # line of the operator


@dataclass(eq=False)
class Logical:
    op: str              # 'and' / 'or'
    left: object
    right: object
    line: int


@dataclass(eq=False)
class Unary:
    op: str              # '-' / 'not'
    operand: object
    line: int


@dataclass(eq=False)
class Call:
    callee: object
    args: list
    line: int            # line of '('


@dataclass(eq=False)
class Index:
    target: object
    index: object
    line: int            # line of '['


@dataclass(eq=False)
class Slice:
    target: object
    low: object
    high: object
    line: int


@dataclass(eq=False)
class MethodCall:
    target: object
    name: str
    args: list
    line: int            # line of the method name


# statements --------------------------------------------------------------------

@dataclass(eq=False)
class Block:
    body: list


@dataclass(eq=False)
class Let:
    name: str
    value: object
    line: int


@dataclass(eq=False)
class FnDecl:
    name: str
    function: FnExpr
    line: int


@dataclass(eq=False)
class Assign:
    name: str
    value: object
    line: int


@dataclass(eq=False)
class IndexAssign:
    target: object
    index: object
    value: object
    line: int


@dataclass(eq=False)
class ExprStmt:
    expr: object


@dataclass(eq=False)
class If:
    branches: list       # [(condition, block, line of if/elif)]
    otherwise: Optional[Block]


@dataclass(eq=False)
class While:
    condition: object
    body: Block
    line: int


@dataclass(eq=False)
class For:
    name: str
    iterable: object
    body: Block
    line: int


@dataclass(eq=False)
class Return:
    value: object


@dataclass(eq=False)
class Break:
    pass


@dataclass(eq=False)
class Continue:
    pass
