"""minire: a small backtracking regular expression engine (see README.md)."""

from .errors import error
from .matcher import DOTALL, IGNORECASE, MULTILINE
from .pattern import Match, Pattern

I = IGNORECASE
M = MULTILINE
S = DOTALL

__all__ = ['compile', 'search', 'match', 'fullmatch', 'findall', 'finditer', 'sub', 'subn', 'split',
           'error', 'Pattern', 'Match', 'IGNORECASE', 'MULTILINE', 'DOTALL', 'I', 'M', 'S']

_cache = {}


def compile(pattern, flags=0):
    if isinstance(pattern, Pattern):
        return pattern
    key = (pattern, flags)
    compiled = _cache.get(key)
    if compiled is None:
        if len(_cache) > 256:
            _cache.clear()
        compiled = _cache[key] = Pattern(pattern, flags)
    return compiled


def search(pattern, string, flags=0):
    return compile(pattern, flags).search(string)


def match(pattern, string, flags=0):
    return compile(pattern, flags).match(string)


def fullmatch(pattern, string, flags=0):
    return compile(pattern, flags).fullmatch(string)


def findall(pattern, string, flags=0):
    return compile(pattern, flags).findall(string)


def finditer(pattern, string, flags=0):
    return compile(pattern, flags).finditer(string)


def sub(pattern, repl, string, count=0, flags=0):
    return compile(pattern, flags).sub(repl, string, count)


def subn(pattern, repl, string, count=0, flags=0):
    return compile(pattern, flags).subn(repl, string, count)


def split(pattern, string, maxsplit=0, flags=0):
    return compile(pattern, flags).split(string, maxsplit)
