"""Pattern parser: text -> syntax tree.

Nodes are tuples:
    ('char', items, negated)        one character: a literal, '.', a category or a class
    ('at', kind)                    kind in 'bol', 'eol'
    ('group', index_or_None, node)
    ('alt', [node, ...])
    ('seq', [node, ...])
    ('rep', node, min, max_or_None, greedy)

A character item is ('lit', ch), ('range', lo, hi), ('cat', letter) or ('any',).

Status: literals, '.', simple classes, groups, alternation and the greedy
quantifiers * + ? work.  Missing: {m,n}, lazy quantifiers, backreferences,
\\b \\B \\A \\Z, escapes inside classes, most error checks.
"""

from .lexer import CATEGORIES, CHAR_ESCAPES, Source


class Parser:
    def __init__(self, pattern):
        self.source = Source(pattern)
        self.groups = 0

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
            source.next()
            if char in '*+?':
                if not items:
                    raise source.error('nothing to repeat', start)
                low, high = {'*': (0, None), '+': (1, None), '?': (0, 1)}[char]
                items[-1] = ('rep', items[-1], low, high, True)
            elif char == '(':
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

    def parse_group(self, start):
        source = self.source
        index = None
        if source.accept('?'):
            if not source.accept(':'):
                raise source.error('unknown extension', start)
        else:
            self.groups += 1
            index = self.groups
        body = self.parse_alternation()
        if not source.accept(')'):
            raise source.error('missing ), unterminated subpattern', start)
        return ('group', index, body)

    def parse_escape(self, start):
        source = self.source
        char = source.next()
        if char is None:
            raise source.error('bad escape (end of pattern)', start)
        if char in CATEGORIES:
            return ('char', (('cat', char),), False)
        if char in CHAR_ESCAPES:
            return ('char', (('lit', CHAR_ESCAPES[char]),), False)
        # TODO: backreferences, \b \B \A \Z, \xhh, bad escapes
        return ('char', (('lit', char),), False)

    def parse_class(self, start):
        source = self.source
        negated = source.accept('^')
        items = []
        while True:
            char = source.next()
            if char is None:
                raise source.error('unterminated character set', start)
            if char == ']':
                return ('char', tuple(items), negated)
            if source.peek() == '-' and source.peek(1) not in (None, ']'):
                source.next()
                high = source.next()
                items.append(('range', char, high))
            else:
                items.append(('lit', char))


def parse(pattern):
    return Parser(pattern).parse()
