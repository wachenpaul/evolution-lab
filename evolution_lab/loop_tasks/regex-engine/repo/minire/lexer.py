"""Character source for the pattern parser."""

from .errors import error

DIGITS = frozenset('0123456789')
HEXDIGITS = frozenset('0123456789abcdefABCDEF')
ASCII_LETTERS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ')
SPECIAL = frozenset('\\.^$*+?{}[]()|')

CHAR_ESCAPES = {'n': '\n', 't': '\t', 'r': '\r', 'f': '\f', 'v': '\v'}
CATEGORIES = frozenset('dDwWsS')


class Source:
    """Reads a pattern one character at a time and remembers the position for error messages."""

    def __init__(self, text):
        self.text = text
        self.pos = 0

    def at_end(self):
        return self.pos >= len(self.text)

    def peek(self, offset=0):
        index = self.pos + offset
        return self.text[index] if index < len(self.text) else None

    def next(self):
        char = self.peek()
        if char is not None:
            self.pos += 1
        return char

    def accept(self, char):
        if self.peek() == char:
            self.pos += 1
            return True
        return False

    def error(self, msg, pos=None):
        return error(msg, self.text, self.pos if pos is None else pos)

    # TODO: \xhh escapes and {m,n} quantifiers are not read yet.
