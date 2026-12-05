"""Backtracking matcher compiled from the syntax tree.

Every node is compiled into a function ``m(i) -> bool`` that matches the node at
position ``i`` and then calls its continuation ``nxt``; ``True`` means the whole
pattern matched.  Group captures live in ``state.caps`` and are undone when a
path fails.  Quantified subpatterns follow Python's rules for repeated empty
iterations (see ``_repeat``).
"""

import sys

IGNORECASE = 2
MULTILINE = 8
DOTALL = 16

_DIGIT = frozenset('0123456789')
_WORD = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_')
_SPACE = frozenset(' \t\n\r\f\v\x1c\x1d\x1e\x1f')
_ASCII = [chr(code) for code in range(128)]


def _category(letter):
    base = {'d': _DIGIT, 'w': _WORD, 's': _SPACE}[letter.lower()]
    return base if letter.islower() else frozenset(_ASCII) - base


def _nonascii_category(letter, char):
    lower = letter.lower()
    result = (char.isdecimal() if lower == 'd' else
              (char.isalnum() or char == '_') if lower == 'w' else char.isspace())
    return result if letter.islower() else not result


def is_word(char):
    return char in _WORD if char < '\x80' else (char.isalnum() or char == '_')


def char_test(items, negated, flags):
    """Predicate for one subject character."""
    members = set()
    for item in items:
        if item[0] == 'lit':
            members.add(item[1])
        elif item[0] == 'range':
            members.update(chr(code) for code in range(ord(item[1]), ord(item[2]) + 1))
        elif item[0] == 'cat':
            members.update(_category(item[1]))
        else:  # any
            members.update(chr(code) for code in range(128) if flags & DOTALL or code != 10)
    if flags & IGNORECASE:
        members.update([char.swapcase() for char in members if char < '\x80' and char.isalpha()])
    ascii_members = frozenset(char for char in members if char < '\x80')
    if negated:
        ascii_members = frozenset(_ASCII) - ascii_members
    big = frozenset(char for char in members if char >= '\x80')
    categories = [item[1] for item in items if item[0] == 'cat']
    any_char = any(item[0] == 'any' for item in items)

    def other(char):
        found = (char in big or any_char or any(_nonascii_category(letter, char) for letter in categories)
                 or any(item[0] == 'range' and item[1] <= char <= item[2] for item in items))
        return found != negated

    def test(char):
        return char in ascii_members if char < '\x80' else other(char)
    return test, ascii_members


class _State:
    __slots__ = ('s', 'end', 'caps', 'rep', 'attempt', 'must_advance', 'match_all', 'match_end', 'match_end_group')


class _Repeat:
    __slots__ = ('count', 'last', 'prev')


class Program:
    def __init__(self, tree, groups, flags):
        self.groups = groups
        self.flags = flags
        self.state = _State()
        self.entry = self._compile(tree, self._success)

    def _success(self, i):
        st = self.state
        if st.match_all and i != st.end:
            return False
        if st.must_advance and i == st.attempt:
            return False
        st.match_end = i
        return True

    def run(self, string, start, end, must_advance=False, match_all=False, anchored=False):
        """Search for a match beginning at ``start`` or later; return (begin, end, caps) or None."""
        st = self.state
        st.s = string
        st.end = end
        st.match_all = match_all
        limit = sys.getrecursionlimit()
        if limit < 100000:
            sys.setrecursionlimit(100000)
        try:
            position = start
            while position <= end:
                st.caps = [-1] * (2 * self.groups + 2)
                st.rep = None
                st.attempt = position
                st.must_advance = must_advance and position == start
                if self.entry(position):
                    caps = st.caps
                    caps[0], caps[1] = position, st.match_end
                    return caps
                if anchored:
                    return None
                position += 1
            return None
        finally:
            st.s = None

    # -- compilation -------------------------------------------------------------------------
    def _compile(self, node, nxt):
        kind = node[0]
        if kind == 'seq':
            for item in reversed(node[1]):
                nxt = self._compile(item, nxt)
            return nxt
        if kind == 'alt':
            branches = [self._compile(branch, nxt) for branch in node[1]]

            def alternation(i):
                for branch in branches:
                    if branch(i):
                        return True
                return False
            return alternation
        if kind == 'char':
            return self._single(node, nxt)
        if kind == 'at':
            return self._anchor(node[1], nxt)
        if kind == 'group':
            return self._group(node[1], node[2], nxt)
        if kind == 'ref':
            return self._backref(node[1], nxt)
        if kind == 'rep':
            body = node[1]
            if body[0] == 'char':
                return self._repeat_single(body, node[2], node[3], node[4], nxt)
            return self._repeat(body, node[2], node[3], node[4], nxt)
        raise AssertionError(kind)

    def _single(self, node, nxt):
        test, _ = char_test(node[1], node[2], self.flags)
        st = self.state

        def single(i):
            return i < st.end and test(st.s[i]) and nxt(i + 1)
        return single

    def _anchor(self, kind, nxt):
        st = self.state
        multiline = self.flags & MULTILINE
        if kind == 'bol':
            if multiline:
                def anchor(i):
                    return (i == 0 or st.s[i - 1] == '\n') and nxt(i)
            else:
                def anchor(i):
                    return i == 0 and nxt(i)
        elif kind == 'eol':
            if multiline:
                def anchor(i):
                    return (i == st.end or st.s[i] == '\n') and nxt(i)
            else:
                def anchor(i):
                    return (i == st.end or (i == st.end - 1 and st.s[i] == '\n')) and nxt(i)
        elif kind == 'A':
            def anchor(i):
                return i == 0 and nxt(i)
        elif kind == 'Z':
            def anchor(i):
                return i == st.end and nxt(i)
        else:
            want = kind == 'b'

            def anchor(i):
                if st.end == 0:
                    return False
                before = i > 0 and is_word(st.s[i - 1])
                after = i < st.end and is_word(st.s[i])
                return ((before != after) == want) and nxt(i)
        return anchor

    def _group(self, index, body, nxt):
        st = self.state

        def record(i):
            st.match_end_group = i
            return True
        inner = self._compile(body, record)

        def group(i):
            if not inner(i):
                return False
            end = st.match_end_group
            if index is None:
                return nxt(end)
            caps = st.caps
            old = caps[2 * index], caps[2 * index + 1]
            caps[2 * index], caps[2 * index + 1] = i, end
            if nxt(end):
                return True
            caps[2 * index], caps[2 * index + 1] = old
            return False
        return group

    def _unused_group(self, index, body, nxt):
        st = self.state
        if index is None:
            return self._compile(body, nxt)
        start_slot, end_slot = 2 * index, 2 * index + 1

        def close(i):
            caps = st.caps
            old = caps[end_slot]
            caps[end_slot] = i
            if nxt(i):
                return True
            caps[end_slot] = old
            return False
        inner = self._compile(body, close)

        def open_(i):
            caps = st.caps
            old = caps[start_slot]
            caps[start_slot] = i
            if inner(i):
                return True
            caps[start_slot] = old
            return False
        return open_

    def _backref(self, number, nxt):
        st = self.state
        ignore = self.flags & IGNORECASE

        def backref(i):
            caps = st.caps
            begin, end = caps[2 * number], caps[2 * number + 1]
            if begin < 0 or end < 0 or end < begin:
                return False
            length = end - begin
            if i + length > st.end:
                return False
            text, other = st.s[begin:end], st.s[i:i + length]
            if ignore:
                text, other = text.lower(), other.lower()
            return text == other and nxt(i + length)
        return backref

    def _repeat_single(self, body, low, high, greedy, nxt):
        test, _ = char_test(body[1], body[2], self.flags)
        st = self.state

        if greedy:
            def repeat(i):
                s = st.s
                limit = st.end if high is None else min(st.end, i + high)
                j = i
                while j < limit and test(s[j]):
                    j += 1
                floor = i + low
                while j >= floor:
                    if nxt(j):
                        return True
                    j -= 1
                return False
        else:
            def repeat(i):
                s = st.s
                limit = st.end if high is None else min(st.end, i + high)
                j = i
                floor = i + low
                if floor > limit:
                    return False
                while j < floor:
                    if not test(s[j]):
                        return False
                    j += 1
                while True:
                    if nxt(j):
                        return True
                    if j < limit and test(s[j]):
                        j += 1
                    else:
                        return False
        return repeat

    def _repeat(self, body_node, low, high, greedy, nxt):
        """General repeat with Python's protection against endless empty iterations.

        Iterations needed to reach ``low`` are always tried.  Beyond that, another
        iteration is tried only if the position differs from where the latest
        optional iteration began (or no optional iteration happened yet).
        """
        st = self.state

        def until(i):
            rep = st.rep
            count = rep.count + 1
            if count < low:
                rep.count = count
                if body(i):
                    return True
                rep.count = count - 1
                return False
            if greedy:
                if (high is None or count < high) and i != rep.last:
                    rep.count = count
                    old_last = rep.last
                    rep.last = i
                    if body(i):
                        return True
                    rep.last = old_last
                    rep.count = count - 1
                st.rep = rep.prev
                if nxt(i):
                    return True
                st.rep = rep
                return False
            st.rep = rep.prev
            if nxt(i):
                return True
            st.rep = rep
            if (high is not None and count >= high) or i == rep.last:
                return False
            rep.count = count
            old_last = rep.last
            rep.last = i
            if body(i):
                return True
            rep.last = old_last
            rep.count = count - 1
            return False

        body = self._compile(body_node, until)

        def repeat(i):
            rep = _Repeat()
            rep.count = -1
            rep.last = -1
            rep.prev = st.rep
            st.rep = rep
            if until(i):
                return True
            st.rep = rep.prev
            return False
        return repeat
