"""Lexer for Pebble.

A token is ``Token(kind, value, line)`` with kind one of:

* ``INT``      value is a Python int
* ``STRING``   value is the decoded text
* ``IDENT``    value is the name
* ``KW``       keyword, value is the word (``let``, ``fn``, ...)
* ``OP``       operator or punctuation, value is its text (``==``, ``{``, ...)
* ``EOF``      end of input; its line is the line of the last real token (1 for an empty program)
"""
from __future__ import annotations

from dataclasses import dataclass

from .errors import PebbleError

KEYWORDS = frozenset('let fn return if elif else while for in break continue true false nil and or not'.split())
OPERATORS = ('==', '!=', '<=', '>=', '+', '-', '*', '/', '%', '<', '>', '=', '(', ')', '[', ']', '{', '}', ',',
             ':', ';', '.')
ESCAPES = {'n': '\n', 't': '\t', '\\': '\\', '"': '"'}


@dataclass(frozen=True)
class Token:
    kind: str
    value: object
    line: int

    def is_op(self, *ops: str) -> bool:
        return self.kind == 'OP' and self.value in ops

    def is_kw(self, *words: str) -> bool:
        return self.kind == 'KW' and self.value in words


def tokenize(source: str) -> list[Token]:
    tokens: list[Token] = []
    i, n, line = 0, len(source), 1
    while i < n:
        ch = source[i]
        if ch == '\n':
            line += 1
            i += 1
            continue
        if ch in ' \t\r':
            i += 1
            continue
        if ch == '#':
            while i < n and source[i] != '\n':
                i += 1
            continue
        if ch.isascii() and ch.isdigit():
            start = i
            while i < n and source[i].isascii() and source[i].isdigit():
                i += 1
            tokens.append(Token('INT', int(source[start:i]), line))
            continue
        if ch.isascii() and (ch.isalpha() or ch == '_'):
            start = i
            while i < n and source[i].isascii() and (source[i].isalnum() or source[i] == '_'):
                i += 1
            word = source[start:i]
            tokens.append(Token('KW' if word in KEYWORDS else 'IDENT', word, line))
            continue
        if ch == '"':
            start_line = line
            i += 1
            parts = []
            while True:
                if i >= n or source[i] == '\n':
                    raise PebbleError('SyntaxError', 'unterminated string', start_line)
                c = source[i]
                if c == '"':
                    i += 1
                    break
                if c == '\\':
                    if i + 1 >= n or source[i + 1] not in ESCAPES:
                        raise PebbleError('SyntaxError', 'invalid escape sequence', line)
                    parts.append(ESCAPES[source[i + 1]])
                    i += 2
                    continue
                parts.append(c)
                i += 1
            tokens.append(Token('STRING', ''.join(parts), start_line))
            continue
        for op in OPERATORS:
            if source.startswith(op, i):
                tokens.append(Token('OP', op, line))
                i += len(op)
                break
        else:
            raise PebbleError('SyntaxError', f'unexpected character {ch!r}', line)
    tokens.append(Token('EOF', None, tokens[-1].line if tokens else 1))
    return tokens
