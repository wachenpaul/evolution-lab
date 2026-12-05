"""Matcher for the syntax tree.

First version: every node returns the end position of its (first) match or
None.  This is simple but wrong for many patterns, because a node never gives
back what it consumed: ``a*a`` cannot match ``aa`` and ``(a|ab)c`` cannot
match ``abc``.  It needs to become a real backtracking matcher.
"""

IGNORECASE = 2
MULTILINE = 8
DOTALL = 16

_DIGIT = frozenset('0123456789')
_WORD = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_')
_SPACE = frozenset(' \t\n\r\f\v')


def _in_category(letter, char):
    base = {'d': _DIGIT, 'w': _WORD, 's': _SPACE}[letter.lower()]
    return (char in base) == letter.islower()


def char_matches(items, negated, char, flags):
    found = False
    for item in items:
        kind = item[0]
        if kind == 'lit':
            found = char == item[1] or (flags & IGNORECASE and char.lower() == item[1].lower())
        elif kind == 'range':
            found = item[1] <= char <= item[2]
        elif kind == 'cat':
            found = _in_category(item[1], char)
        else:
            found = char != '\n' or bool(flags & DOTALL)
        if found:
            break
    return found != negated


class Program:
    def __init__(self, tree, groups, flags):
        self.tree = tree
        self.groups = groups
        self.flags = flags

    def run(self, string, start, end, anchored=False):
        """Return the capture list of the first match at ``start`` or later, or None."""
        for position in range(start, end + 1):
            caps = [-1] * (2 * self.groups + 2)
            stop = self._match(self.tree, string, position, end, caps)
            if stop is not None:
                caps[0], caps[1] = position, stop
                return caps
            if anchored:
                break
        return None

    def _match(self, node, s, i, end, caps):
        kind = node[0]
        if kind == 'seq':
            for item in node[1]:
                i = self._match(item, s, i, end, caps)
                if i is None:
                    return None
            return i
        if kind == 'alt':
            for branch in node[1]:
                result = self._match(branch, s, i, end, caps)
                if result is not None:
                    return result
            return None
        if kind == 'char':
            if i < end and char_matches(node[1], node[2], s[i], self.flags):
                return i + 1
            return None
        if kind == 'at':
            if node[1] == 'bol':
                return i if i == 0 or (self.flags & MULTILINE and s[i - 1] == '\n') else None
            return i if i == end or (self.flags & MULTILINE and s[i] == '\n') else None
        if kind == 'group':
            result = self._match(node[2], s, i, end, caps)
            if result is not None and node[1] is not None:
                caps[2 * node[1]], caps[2 * node[1] + 1] = i, result
            return result
        if kind == 'rep':
            _, body, low, high, _greedy = node
            count = 0
            while high is None or count < high:
                result = self._match(body, s, i, end, caps)
                if result is None or result == i:
                    break
                i = result
                count += 1
            return i if count >= low else None
        raise NotImplementedError(kind)
