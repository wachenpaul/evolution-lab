"""Compiled pattern and match objects."""

from .errors import error
from .lexer import ASCII_LETTERS, DIGITS
from .matcher import Program
from .parser import parse

_TEMPLATE_ESCAPES = {'n': '\n', 't': '\t', 'r': '\r', 'f': '\f', 'v': '\v', 'a': '\a', 'b': '\b'}


def _clamp(string, pos, endpos):
    length = len(string)
    pos = min(max(pos, 0), length)
    endpos = length if endpos is None else min(max(endpos, 0), length)
    return pos, endpos


def parse_template(template, groups):
    """Return a list of str parts and int group numbers."""
    parts = []
    literal = []
    index = 0
    while index < len(template):
        char = template[index]
        if char != '\\':
            literal.append(char)
            index += 1
            continue
        if index + 1 >= len(template):
            raise error('bad escape (end of pattern)', template, index)
        nxt = template[index + 1]
        if nxt == 'g':
            if index + 2 >= len(template) or template[index + 2] != '<':
                raise error('missing <', template, index + 2)
            close = template.find('>', index + 3)
            if close < 0:
                raise error('missing >, unterminated name', template, index + 3)
            name = template[index + 3:close]
            if not name:
                raise error('missing group name', template, index + 3)
            if not all(char in DIGITS for char in name):
                raise error(f'bad character in group name {name!r}', template, index + 3)
            group = int(name)
            if group > groups:
                raise error(f'invalid group reference {group}', template, index + 3)
            parts.append(''.join(literal))
            literal = []
            parts.append(group)
            index = close + 1
        elif nxt in DIGITS:
            if nxt == '0':
                raise error('octal escapes are not supported', template, index)
            end = index + 2
            if end < len(template) and template[end] in DIGITS:
                end += 1
            group = int(template[index + 1:end])
            if group > groups:
                raise error(f'invalid group reference {group}', template, index + 1)
            parts.append(''.join(literal))
            literal = []
            parts.append(group)
            index = end
        elif nxt == '\\':
            literal.append('\\')
            index += 2
        elif nxt in _TEMPLATE_ESCAPES:
            literal.append(_TEMPLATE_ESCAPES[nxt])
            index += 2
        elif nxt in ASCII_LETTERS:
            raise error('bad escape \\' + nxt, template, index)
        else:
            literal.append('\\' + nxt)
            index += 2
    parts.append(''.join(literal))
    return [part for part in parts if part != '']


def _expand(parts, match):
    return ''.join(part if isinstance(part, str) else (match.group(part) or '') for part in parts)


class Match:
    def __init__(self, pattern, string, pos, endpos, caps):
        self.re = pattern
        self.string = string
        self.pos = pos
        self.endpos = endpos
        self._caps = tuple(caps)

    def _index(self, group):
        if not isinstance(group, int) or isinstance(group, bool) or not 0 <= group <= self.re.groups:
            raise IndexError('no such group')
        return group

    def span(self, group=0):
        group = self._index(group)
        begin, end = self._caps[2 * group], self._caps[2 * group + 1]
        if begin < 0 or end < 0:
            return (-1, -1)
        return (begin, end)

    def start(self, group=0):
        return self.span(group)[0]

    def end(self, group=0):
        return self.span(group)[1]

    def _group(self, group):
        begin, end = self.span(group)
        return None if begin < 0 else self.string[begin:end]

    def group(self, *groups):
        if not groups:
            return self._group(0)
        if len(groups) == 1:
            return self._group(groups[0])
        return tuple(self._group(group) for group in groups)

    def __getitem__(self, group):
        return self._group(group)

    def groups(self, default=None):
        return tuple(default if value is None else value
                     for value in (self._group(index) for index in range(1, self.re.groups + 1)))

    def expand(self, template):
        return _expand(parse_template(template, self.re.groups), self)

    def __repr__(self):
        return f'<minire.Match object; span={self.span()!r}, match={self.group()!r}>'


class Pattern:
    def __init__(self, pattern, flags=0):
        if not isinstance(pattern, str):
            raise TypeError('pattern must be a str')
        self.pattern = pattern
        self.flags = flags
        tree, self.groups = parse(pattern)
        self._program = Program(tree, self.groups, flags)

    def __repr__(self):
        return f'minire.compile({self.pattern!r})'

    def _match(self, string, start, endpos, origin, must_advance=False, match_all=False, anchored=False):
        caps = self._program.run(string, start, endpos, must_advance, match_all, anchored)
        return None if caps is None else Match(self, string, origin, endpos, caps)

    def search(self, string, pos=0, endpos=None):
        pos, endpos = _clamp(string, pos, endpos)
        if endpos < pos:
            return None
        return self._match(string, pos, endpos, pos)

    def match(self, string, pos=0, endpos=None):
        pos, endpos = _clamp(string, pos, endpos)
        if endpos < pos:
            return None
        return self._match(string, pos, endpos, pos, anchored=True)

    def fullmatch(self, string, pos=0, endpos=None):
        pos, endpos = _clamp(string, pos, endpos)
        if endpos < pos:
            return None
        return self._match(string, pos, endpos, pos, match_all=True, anchored=True)

    def finditer(self, string, pos=0, endpos=None):
        pos, endpos = _clamp(string, pos, endpos)
        return self._iterate(string, pos, endpos, 0)

    def _iterate(self, string, pos, endpos, limit):
        if endpos < pos:
            return
        position, must_advance, found = pos, False, 0
        while position <= endpos and (not limit or found < limit):
            match = self._match(string, position, endpos, pos, must_advance=must_advance)
            if match is None:
                return
            found += 1
            yield match
            begin, end = match.span()
            must_advance = begin == end
            position = end

    def findall(self, string, pos=0, endpos=None):
        result = []
        for match in self.finditer(string, pos, endpos):
            if self.groups == 0:
                result.append(match.group())
            elif self.groups == 1:
                result.append(match.group(1) or '')
            else:
                result.append(match.groups(''))
        return result

    def subn(self, repl, string, count=0):
        if callable(repl):
            def replace(match):
                value = repl(match)
                return '' if value is None else value
        else:
            parts = parse_template(repl, self.groups)

            def replace(match):
                return _expand(parts, match)
        pieces, last, done = [], 0, 0
        for match in self._iterate(string, 0, len(string), count):
            begin, end = match.span()
            pieces.append(string[last:begin])
            pieces.append(replace(match))
            last = end
            done += 1
        pieces.append(string[last:])
        return ''.join(pieces), done

    def sub(self, repl, string, count=0):
        return self.subn(repl, string, count)[0]

    def split(self, string, maxsplit=0):
        pieces, last = [], 0
        for match in self._iterate(string, 0, len(string), maxsplit):
            begin, end = match.span()
            pieces.append(string[last:begin])
            pieces.extend(match.groups())
            last = end
        pieces.append(string[last:])
        return pieces
