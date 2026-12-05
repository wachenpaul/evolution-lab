"""Command line: ``python -m minisql SCRIPT`` runs every statement of a script file."""
from __future__ import annotations

import sys

from .database import Database
from .errors import SQLError
from .tokenizer import tokenize


def split_statements(text: str) -> list[str]:
    """Split at ';' outside string literals and '--' comments; drop empty statements."""
    statements, current, i, n = [], [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "'":
            end = i + 1
            while end < n:
                if text[end] == "'":
                    if text.startswith("''", end):
                        end += 2
                        continue
                    break
                end += 1
            current.append(text[i:end + 1])
            i = end + 1
        elif text.startswith('--', i):
            end = text.find('\n', i)
            end = n if end < 0 else end
            current.append(text[i:end])
            i = end
        elif ch == ';':
            statements.append(''.join(current))
            current = []
            i += 1
        else:
            current.append(ch)
            i += 1
    statements.append(''.join(current))
    return [s for s in statements if _has_code(s)]


def _has_code(statement: str) -> bool:
    try:
        return len(tokenize(statement)) > 1
    except SQLError:
        return True


def format_value(value) -> str:
    if value is None:
        return ''
    if type(value) is float:
        return repr(value)
    return str(value)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print('usage: python -m minisql SCRIPT', file=sys.stderr)
        return 2
    with open(argv[0], encoding='utf-8') as handle:
        text = handle.read()
    database = Database()
    status = 0
    for statement in split_statements(text):
        try:
            rows = database.execute(statement)
        except SQLError as error:
            print(f'Error: {error}')
            status = 1
            continue
        for row in rows:
            print('|'.join(format_value(value) for value in row))
    return status
