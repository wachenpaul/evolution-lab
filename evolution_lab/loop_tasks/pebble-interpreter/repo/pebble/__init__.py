"""Pebble: a small dynamically typed language."""
from __future__ import annotations

import sys
import threading

from .errors import PebbleError

__all__ = ['PebbleError', 'run', 'main']


def run(source: str, out=None, err=None) -> int:
    """Run a Pebble program. Output goes to ``out``, the error line to ``err``. Returns the exit status."""
    from .interpreter import execute
    from .parser import parse
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    try:
        program = parse(source)
        execute(program, out)
    except PebbleError as error:
        out.flush()
        err.write(f'{error}\n')
        return 1
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        sys.stderr.write('usage: python -m pebble PROGRAM\n')
        return 2
    with open(argv[0], encoding='utf-8') as handle:
        source = handle.read()
    sys.set_int_max_str_digits(0)
    sys.setrecursionlimit(200000)
    threading.stack_size(512 * 1024 * 1024)
    status = []
    worker = threading.Thread(target=lambda: status.append(run(source)))
    worker.start()
    worker.join()
    sys.stdout.flush()
    return status[0] if status else 1
