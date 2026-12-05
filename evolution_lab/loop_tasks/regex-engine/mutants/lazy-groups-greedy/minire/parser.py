"""Pattern parser: text -> syntax tree.

Nodes are tuples:
    ('char', test_items, negated)   one character: a literal, '.', a category or a class
    ('at', kind)                    kind in 'bol', 'eol', 'A', 'Z', 'b', 'B'
    ('group', index_or_None, node)
    ('alt', [node, ...])
    ('seq', [node, ...])
    ('rep', node, min, max_or_None, greedy)
    ('ref', group_number)

A character item is ('lit', ch), ('range', lo, hi), ('cat', letter) or ('any',).
"""

from .lexer import ASCII_LETTERS, CATEGORIES, CHAR_ESCAPES, DIGITS, Source

MAX_REPEAT = 65535


class Parser:
    def __init__(self, pattern):
        self.source = Source(pattern)
        self.groups = 0
        self.open_groups = set()

    def parse(self):
        node = self.parse_alternation()
        if not self.source.at_end():
            raise self.source.error('unbalanced parenthesis')
        return node, self.groups

    def parse_alternation(self):
        branches = [self.parse_sequence()]
        while self.source.accept('|'):
            branches.append(self.parse_sequence())
        return branches[0] if len(branches) == 1 else ('alt', branches)

    def parse_sequence(self):
        source = self.source
        items = []
        while True:
            char = source.peek()
            if char is None or char in '|)':
                return ('seq', items)
            start = source.pos
            if char in '*+?' or (char == '{' and self._brace_is_quantifier()):
                self.apply_quantifier(items, start)
                continue
            source.next()
            if char == '(':
                items.append(self.parse_group(start))
            elif char == '[':
                items.append(self.parse_class(start))
            elif char == '.':
                items.append(('char', (('any',),), False))
            elif char == '^':
                items.append(('at', 'bol'))
            elif char == '$':
                items.append(('at', 'eol'))
            elif char == '\\':
                items.append(self.parse_escape(start))
            else:
                items.append(('char', (('lit', char),), False))

    def _brace_is_quantifier(self):
        saved = self.source.pos
        result = self.source.read_quantifier_braces()
        self.source.pos = saved
        return result is not None

    def apply_quantifier(self, items, start):
        source = self.source
        char = source.next()
        if char == '*':
            low, high = 0, None
        elif char == '+':
            low, high = 1, None
        elif char == '?':
            low, high = 0, 1
        else:
            source.pos -= 1
            low, high = source.read_quantifier_braces()
            if low > MAX_REPEAT or (high is not None and high > MAX_REPEAT):
                raise source.error('the repetition number is too large', start)
            if high is not None and high < low:
                raise source.error('min repeat greater than max repeat', start)
        if not items or items[-1][0] == 'at':
            raise source.error('nothing to repeat', start)
        if items[-1][0] == 'rep':
            raise source.error('multiple repeat', start)
        greedy = not source.accept('?')
        if greedy and source.peek() == '+':
            raise source.error('possessive quantifiers are not supported', source.pos)
        items[-1] = ('rep', items[-1], low, high, greedy)

    def parse_group(self, start):
        source = self.source
        index = None
        if source.accept('?'):
            if not source.accept(':'):
                raise source.error('unknown extension', start)
        else:
            self.groups += 1
            index = self.groups
            self.open_groups.add(index)
        body = self.parse_alternation()
        if not source.accept(')'):
            raise source.error('missing ), unterminated subpattern', start)
        if index is not None:
            self.open_groups.discard(index)
        return ('group', index, body)

    def parse_escape(self, start):
        source = self.source
        char = source.next()
        if char is None:
            raise source.error('bad escape (end of pattern)', start)
        if char in DIGITS:
            if char == '0':
                raise source.error('octal escapes are not supported', start)
            number = char
            if source.peek() is not None and source.peek() in DIGITS:
                number += source.next()
            group = int(number)
            if group > self.groups:
                raise source.error(f'invalid group reference {group}', start + 1)
            if group in self.open_groups:
                raise source.error('cannot refer to an open group', start)
            return ('ref', group)
        if char in CATEGORIES:
            return ('char', (('cat', char),), False)
        if char in 'bBAZ':
            return ('at', char)
        if char in CHAR_ESCAPES:
            return ('char', (('lit', CHAR_ESCAPES[char]),), False)
        if char == 'x':
            return ('char', (('lit', source.read_hex_escape(start)),), False)
        if char in ASCII_LETTERS:
            raise source.error('bad escape \\' + char, start)
        return ('char', (('lit', char),), False)

    def parse_class_item(self):
        """One class member: ('lit', ch) or ('cat', letter)."""
        source = self.source
        start = source.pos
        char = source.next()
        if char != '\\':
            return ('lit', char)
        char = source.next()
        if char is None:
            raise source.error('unterminated character set')
        if char in CATEGORIES:
            return ('cat', char)
        if char == 'b':
            return ('lit', '\b')
        if char in CHAR_ESCAPES:
            return ('lit', CHAR_ESCAPES[char])
        if char == 'x':
            return ('lit', source.read_hex_escape(start))
        if char in ASCII_LETTERS or char in DIGITS:
            raise source.error('bad escape \\' + char, start)
        return ('lit', char)

    def parse_class(self, start):
        source = self.source
        negated = source.accept('^')
        items = []
        first = True
        while True:
            char = source.peek()
            if char is None:
                raise source.error('unterminated character set', start)
            if char == ']' and not first:
                source.next()
                return ('char', tuple(items), negated)
            first = False
            item_start = source.pos
            item = self.parse_class_item()
            if source.peek() == '-' and source.peek(1) is not None and source.peek(1) != ']':
                source.next()
                high = self.parse_class_item()
                if item[0] != 'lit' or high[0] != 'lit' or ord(item[1]) > ord(high[1]):
                    raise source.error('bad character range', item_start)
                items.append(('range', item[1], high[1]))
            else:
                if source.peek() == '-' and source.peek(1) is None:
                    raise source.error('unterminated character set', start)
                items.append(item)


def parse(pattern):
    return Parser(pattern).parse()
