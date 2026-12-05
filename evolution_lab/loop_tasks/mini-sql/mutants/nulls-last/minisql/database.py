"""Catalog and statement execution."""
from __future__ import annotations

from dataclasses import dataclass, field

from . import nodes as n
from . import values as v
from .errors import SQLError
from .executor import evaluate, run_select
from .parser import parse
from .planner import Planner, Scope


@dataclass
class Table:
    name: str
    columns: list
    rows: list = field(default_factory=list)

    def column_index(self, name: str):
        for index, column in enumerate(self.columns):
            if column.name.lower() == name.lower():
                return index
        return None

    def scope(self) -> Scope:
        return Scope([(self.name.lower(), column.name.lower(), column.name) for column in self.columns])


class Database:
    def __init__(self):
        self.tables: dict[str, Table] = {}

    def execute(self, sql: str) -> list[tuple]:
        statement = parse(sql)
        if isinstance(statement, n.Select):
            plan = Planner(self).select(statement, [])
            return run_select(plan, ())
        handler = {n.CreateTable: self._create, n.DropTable: self._drop, n.Insert: self._insert,
                   n.Update: self._update, n.Delete: self._delete}[type(statement)]
        handler(statement)
        return []

    # DDL ---------------------------------------------------------------------
    def _table(self, name: str) -> Table:
        table = self.tables.get(name.lower())
        if table is None:
            raise SQLError(f'no such table: {name}')
        return table

    def _create(self, statement: n.CreateTable) -> None:
        if statement.name.lower() in self.tables:
            raise SQLError(f'table {statement.name} already exists')
        seen = set()
        for column in statement.columns:
            if column.name.lower() in seen:
                raise SQLError(f'duplicate column name: {column.name}')
            seen.add(column.name.lower())
        if sum(column.primary_key for column in statement.columns) > 1:
            raise SQLError(f'table {statement.name} has more than one primary key')
        self.tables[statement.name.lower()] = Table(statement.name, statement.columns)

    def _drop(self, statement: n.DropTable) -> None:
        self._table(statement.name)
        del self.tables[statement.name.lower()]

    # DML ---------------------------------------------------------------------
    def _insert(self, statement: n.Insert) -> None:
        table = self._table(statement.table)
        width = len(table.columns)
        if statement.columns is None:
            targets = list(range(width))
            for row in statement.rows:
                if len(row) != width:
                    raise SQLError(f'table {statement.table} has {width} columns but {len(row)} values were supplied')
        else:
            targets = []
            for name in statement.columns:
                index = table.column_index(name)
                if index is None:
                    raise SQLError(f'table {statement.table} has no column named {name}')
                targets.append(index)
            for row in statement.rows:
                if len(row) != len(targets):
                    raise SQLError(f'{len(row)} values for {len(targets)} columns')
        planner = Planner(self)
        for row in statement.rows:
            for expr in row:
                planner.bind(expr, [], False)
        new_rows = []
        for row in statement.rows:
            record = [None] * width
            for index, expr in zip(targets, row):
                record[index] = evaluate(expr, ((),))
            new_rows.append(self._checked(table, record))
            self._check_unique(table, table.rows + new_rows)
        table.rows.extend(new_rows)

    def _checked(self, table: Table, record: list) -> list:
        for index, column in enumerate(table.columns):
            value = record[index]
            if value is None:
                if column.not_null or column.primary_key:
                    raise SQLError(f'NOT NULL constraint failed: {table.name}.{column.name}')
                continue
            if column.type == 'REAL' and type(value) is int:
                record[index] = float(value)
            elif v.type_name(value) != column.type:
                raise SQLError(f'cannot store {v.type_name(value)} value in {column.type} column '
                               f'{table.name}.{column.name}')
        return record

    def _check_unique(self, table: Table, rows: list) -> None:
        for index, column in enumerate(table.columns):
            if not (column.primary_key or column.unique):
                continue
            seen = set()
            for row in rows:
                value = row[index]
                if value is None:
                    continue
                if value in seen:
                    raise SQLError(f'UNIQUE constraint failed: {table.name}.{column.name}')
                seen.add(value)

    def _update(self, statement: n.Update) -> None:
        table = self._table(statement.table)
        scope = [table.scope()]
        planner = Planner(self)
        targets = []
        for name, expr in statement.assignments:
            index = table.column_index(name)
            if index is None:
                raise SQLError(f'no such column: {name}')
            planner.bind(expr, scope, False)
            targets.append((index, expr))
        if statement.where is not None:
            planner.bind(statement.where, scope, False)
        result = []
        for row in table.rows:
            current = (tuple(row),)
            if statement.where is None or v.truth(evaluate(statement.where, current)) is True:
                record = list(row)
                for index, expr in targets:
                    record[index] = evaluate(expr, current)
                row = self._checked(table, record)
            result.append(row)
        self._check_unique(table, result)
        table.rows = result

    def _delete(self, statement: n.Delete) -> None:
        table = self._table(statement.table)
        if statement.where is None:
            table.rows = []
            return
        Planner(self).bind(statement.where, [table.scope()], False)
        table.rows = [row for row in table.rows
                      if v.truth(evaluate(statement.where, (tuple(row),))) is not True]
