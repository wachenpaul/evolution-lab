"""Command line: ``python -m minisql SCRIPT``."""
import sys

from .database import Database
from .errors import SQLError


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    database = Database()
    with open(argv[0], encoding='utf-8') as handle:
        text = handle.read()
    for statement in text.split(';'):   # FIXME: breaks on ';' inside strings and comments
        if not statement.strip():
            continue
        try:
            rows = database.execute(statement)
        except SQLError as error:
            print(f'Error: {error}')
            continue
        for row in rows:
            print('|'.join('' if value is None else str(value) for value in row))
    return 0
