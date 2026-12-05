"""Compiled pattern and match objects."""

from .matcher import Program
from .parser import parse


def _clamp(string, pos, endpos):
    length = len(string)
    pos = min(max(pos, 0), length)
    endpos = length if endpos is None else min(max(endpos, 0), length)
    return pos, endpos


class Match:
    def __init__(self, pattern, string, pos, endpos, caps):
        self.re = pattern
        self.string = string
        self.pos = pos
        self.endpos = endpos
        self._caps = tuple(caps)

    def span(self, group=0):
        begin, end = self._caps[2 * group], self._caps[2 * group + 1]
        return (begin, end)

    def start(self, group=0):
        return self.span(group)[0]

    def end(self, group=0):
        return self.span(group)[1]

    def group(self, *groups):
        if not groups:
            groups = (0,)
        values = []
        for group in groups:
            begin, end = self.span(group)
            values.append(None if begin < 0 else self.string[begin:end])
        return values[0] if len(values) == 1 else tuple(values)

    def __getitem__(self, group):
        return self.group(group)

    def groups(self, default=None):
        return tuple(default if value is None else value
                     for value in (self.group(index) for index in range(1, self.re.groups + 1)))

    def expand(self, template):
        raise NotImplementedError('templates are not implemented yet')

    def __repr__(self):
        return f'<minire.Match object; span={self.span()!r}, match={self.group()!r}>'


class Pattern:
    def __init__(self, pattern, flags=0):
        self.pattern = pattern
        self.flags = flags
        tree, self.groups = parse(pattern)
        self._program = Program(tree, self.groups, flags)

    def __repr__(self):
        return f'minire.compile({self.pattern!r})'

    def search(self, string, pos=0, endpos=None):
        pos, endpos = _clamp(string, pos, endpos)
        caps = self._program.run(string, pos, endpos)
        return None if caps is None else Match(self, string, pos, endpos, caps)

    def match(self, string, pos=0, endpos=None):
        pos, endpos = _clamp(string, pos, endpos)
        caps = self._program.run(string, pos, endpos, anchored=True)
        return None if caps is None else Match(self, string, pos, endpos, caps)

    def fullmatch(self, string, pos=0, endpos=None):
        match = self.match(string, pos, endpos)
        if match is not None and match.end() == _clamp(string, pos, endpos)[1]:
            return match
        return None

    def finditer(self, string, pos=0, endpos=None):
        pos, endpos = _clamp(string, pos, endpos)
        while pos <= endpos:
            match = self.search(string, pos, endpos)
            if match is None:
                return
            yield match
            pos = match.end() if match.end() > match.start() else match.end() + 1

    def findall(self, string, pos=0, endpos=None):
        result = []
        for match in self.finditer(string, pos, endpos):
            if self.groups == 0:
                result.append(match.group())
            elif self.groups == 1:
                result.append(match.group(1))
            else:
                result.append(match.groups())
        return result

    def sub(self, repl, string, count=0):
        raise NotImplementedError('sub is not implemented yet')

    def subn(self, repl, string, count=0):
        raise NotImplementedError('subn is not implemented yet')

    def split(self, string, maxsplit=0):
        raise NotImplementedError('split is not implemented yet')
