"""Catalog and statement dispatch."""
from __future__ import annotations

from . import nodes as n
from .errors import SQLError
from .executor import evaluate, run_select
from .parser import parse


class Table:
    def __init__(self, name, columns):
        self.name = name
        self.columns = columns
        self.rows = []


class Database:
    def __init__(self):
        self.tables = {}

    def table(self, name):
        try:
            return self.tables[name.lower()]
        except KeyError:
            raise SQLError(f'no such table: {name}') from None

    def execute(self, sql):
        stmt = parse(sql)
        if isinstance(stmt, n.Select):
            return run_select(self, stmt)
        if isinstance(stmt, n.CreateTable):
            if stmt.name.lower() in self.tables:
                raise SQLError(f'table {stmt.name} already exists')
            self.tables[stmt.name.lower()] = Table(stmt.name, stmt.columns)
            return []
        if isinstance(stmt, n.Insert):
            table = self.table(stmt.table)
            for row in stmt.rows:
                table.rows.append([evaluate(expr, {}) for expr in row])
            return []
        raise SQLError('unsupported statement')
