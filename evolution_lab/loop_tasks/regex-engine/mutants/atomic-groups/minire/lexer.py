"""Character source for the pattern parser."""

from .errors import error

DIGITS = frozenset('0123456789')
HEXDIGITS = frozenset('0123456789abcdefABCDEF')
ASCII_LETTERS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ')
SPECIAL = frozenset('\\.^$*+?{}[]()|')

# Escapes that stand for a single character, in patterns and in templates.
CHAR_ESCAPES = {'n': '\n', 't': '\t', 'r': '\r', 'f': '\f', 'v': '\v', 'a': '\a'}
CATEGORIES = frozenset('dDwWsS')


class Source:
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

    def read_hex_escape(self, start):
        """After ``\\x``: exactly two hexadecimal digits."""
        digits = self.text[self.pos:self.pos + 2]
        if len(digits) != 2 or not all(char in HEXDIGITS for char in digits):
            raise self.error('incomplete escape \\x' + digits, start)
        self.pos += 2
        return chr(int(digits, 16))

    def read_quantifier_braces(self):
        """At ``{``: return (min, max) and consume, or None (a literal brace) without consuming."""
        text, index = self.text, self.pos + 1
        start = index
        while index < len(text) and text[index] in DIGITS:
            index += 1
        low = text[start:index]
        high = low
        if index < len(text) and text[index] == ',':
            index += 1
            start = index
            while index < len(text) and text[index] in DIGITS:
                index += 1
            high = text[start:index]
        if index >= len(text) or text[index] != '}':
            return None
        if not low and not high and text[self.pos + 1] != ',':
            return None
        if index == self.pos + 2 and text[self.pos + 1] == ',':
            pass  # "{,}" counts as {0,}
        self.pos = index + 1
        minimum = int(low) if low else 0
        maximum = int(high) if high else None
        return minimum, maximum
