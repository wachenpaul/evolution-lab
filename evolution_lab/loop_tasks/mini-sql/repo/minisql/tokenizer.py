"""Tokenizer for the minisql dialect.

A token is a ``Token(kind, value, pos)``:

* ``KW``     reserved keyword, value upper-cased (``SELECT``)
* ``ID``     identifier, value as written (``Price``)
* ``INT``    integer literal, value is an ``int``
* ``REAL``   real literal, value is a ``float``
* ``STR``    string literal, value is the decoded text
* ``OP``     operator or punctuation (``<=``, ``||``, ``(`` ...)
* ``EOF``    end of input
"""
from __future__ import annotations

from dataclasses import dataclass

from .errors import SQLError

KEYWORDS = frozenset('''
    ALL AND AS ASC BETWEEN BY CASE CREATE CROSS DELETE DESC DISTINCT DROP ELSE END EXISTS FROM GROUP HAVING IN
    INNER INSERT INTO IS JOIN KEY LEFT LIKE LIMIT NOT NULL OFFSET ON OR ORDER OUTER PRIMARY SELECT SET TABLE THEN
    UNIQUE UPDATE VALUES WHEN WHERE
'''.split())

OPERATORS = ('||', '<=', '>=', '<>', '!=', '==', '=', '<', '>', '+', '-', '*', '/', '%', '(', ')', ',', '.', ';')


@dataclass(frozen=True)
class Token:
    kind: str
    value: object
    pos: int

    def is_kw(self, *words: str) -> bool:
        return self.kind == 'KW' and self.value in words

    def is_op(self, *ops: str) -> bool:
        return self.kind == 'OP' and self.value in ops


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in ' \t\r\n':
            i += 1
            continue
        if text.startswith('--', i):
            end = text.find('\n', i)
            i = n if end < 0 else end + 1
            continue
        start = i
        if ch.isascii() and (ch.isalpha() or ch == '_'):
            while i < n and text[i].isascii() and (text[i].isalnum() or text[i] == '_'):
                i += 1
            word = text[start:i]
            if word.upper() in KEYWORDS:
                tokens.append(Token('KW', word.upper(), start))
            else:
                tokens.append(Token('ID', word, start))
            continue
        if ch.isascii() and ch.isdigit():
            while i < n and text[i].isascii() and text[i].isdigit():
                i += 1
            if i < n and text[i] == '.':
                i += 1
                if not (i < n and text[i].isascii() and text[i].isdigit()):
                    raise SQLError(f'syntax error: malformed number at position {start}')
                while i < n and text[i].isascii() and text[i].isdigit():
                    i += 1
                tokens.append(Token('REAL', float(text[start:i]), start))
            else:
                tokens.append(Token('INT', int(text[start:i]), start))
            if i < n and (text[i].isalpha() or text[i] == '_'):
                raise SQLError(f'syntax error: malformed number at position {start}')
            continue
        if ch == "'":
            i += 1
            parts = []
            while True:
                if i >= n:
                    raise SQLError(f'syntax error: unterminated string at position {start}')
                if text[i] == "'":
                    if text.startswith("''", i):
                        parts.append("'")
                        i += 2
                        continue
                    i += 1
                    break
                parts.append(text[i])
                i += 1
            tokens.append(Token('STR', ''.join(parts), start))
            continue
        for op in OPERATORS:
            if text.startswith(op, i):
                tokens.append(Token('OP', op, start))
                i += len(op)
                break
        else:
            raise SQLError(f'syntax error: unexpected character {ch!r} at position {start}')
    tokens.append(Token('EOF', None, n))
    return tokens
