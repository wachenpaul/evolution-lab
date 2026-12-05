"""Hidden check for regex-engine (trusted side).

Expected values come from Python's own ``re`` module.  Random patterns are
drawn from a grammar of the specified subset; subjects are sampled from the
pattern so that many of them match.  The trusted reference engine (reference/)
is used only to bound the work of a case (a deterministic count of matcher
calls), so that no hidden case needs more than a modest amount of backtracking.
"""

import importlib.util
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
FLAG_BITS = {'I': re.IGNORECASE, 'M': re.MULTILINE, 'S': re.DOTALL}
POOL = 'abcabcABCxyz0129 _-.,;:!@#\n\t\x0b\x0c\r\x1c\x1f()[]{}|*+?^$\\/\'"'
LETTERS = 'abc'
CALL_BUDGET = 60000


# -- shared observation encoding (the driver bootstrap has a byte-identical copy) -----------------
def flags_value(names):
    value = 0
    for name in names:
        value |= FLAG_BITS[name]
    return value


def encode_match(match, groups):
    if match is None:
        return None
    return ['M', list(match.span()), [list(match.span(index)) for index in range(1, groups + 1)],
            match.group(), list(match.groups()), list(match.groups('~'))]


def encode_value(value):
    if isinstance(value, tuple):
        return [encode_value(item) for item in value]
    if isinstance(value, list):
        return [encode_value(item) for item in value]
    return value


CALLABLES = {
    'upper': lambda m: m.group().upper(),
    'span': lambda m: '[%d:%d]' % m.span(),
    'groups': lambda m: '|'.join('-' if g is None else g for g in m.groups()),
}


def run_op(module, pattern, op):
    """Execute one operation with module ``module`` (re or minire) and encode the outcome."""
    kind = op['op']
    try:
        if kind == 'search' or kind == 'match' or kind == 'fullmatch':
            method = getattr(pattern, kind)
            args = [op['s']] + ([op['pos']] if 'pos' in op else []) + ([op['endpos']] if 'endpos' in op else [])
            return encode_match(method(*args), pattern.groups)
        if kind == 'findall':
            args = [op['s']] + ([op['pos']] if 'pos' in op else []) + ([op['endpos']] if 'endpos' in op else [])
            return encode_value(pattern.findall(*args))
        if kind == 'finditer':
            args = [op['s']] + ([op['pos']] if 'pos' in op else []) + ([op['endpos']] if 'endpos' in op else [])
            return [encode_match(match, pattern.groups) for match in pattern.finditer(*args)]
        if kind == 'sub':
            repl = CALLABLES[op['call']] if 'call' in op else op['repl']
            return pattern.sub(repl, op['s'], op.get('count', 0))
        if kind == 'subn':
            repl = CALLABLES[op['call']] if 'call' in op else op['repl']
            return list(pattern.subn(repl, op['s'], op.get('count', 0)))
        if kind == 'split':
            return pattern.split(op['s'], op.get('maxsplit', 0))
        if kind == 'expand':
            match = pattern.search(op['s'])
            return None if match is None else match.expand(op['repl'])
        if kind == 'group-index':
            match = pattern.search(op['s'])
            return None if match is None else encode_value(match.group(*op['args']))
        if kind == 'module':
            function = getattr(module, op['fn'])
            flags = flags_value(op.get('flags', ''))
            if op['fn'] in ('search', 'match', 'fullmatch'):
                return encode_match(function(op['p'], op['s'], flags), module.compile(op['p'], flags).groups)
            if op['fn'] == 'findall':
                return encode_value(function(op['p'], op['s'], flags))
            if op['fn'] == 'sub':
                return function(op['p'], op['repl'], op['s'], count=op.get('count', 0), flags=flags)
            if op['fn'] == 'split':
                return function(op['p'], op['s'], maxsplit=op.get('maxsplit', 0), flags=flags)
        return ['BADOP']
    except module.error:
        return ['ERR', 'error']
    except Exception as exc:  # noqa: BLE001 - the type name is the observation
        return ['ERR', type(exc).__name__]
# -- end of shared encoding -----------------------------------------------------------------------


def _reference():
    name = 'regex_engine_reference_minire'
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / 'reference' / 'minire' / '__init__.py',
                                                  submodule_search_locations=[str(HERE / 'reference' / 'minire')])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class _Budget(BaseException):
    pass


def reference_cost(case):
    """Number of Python calls the reference engine makes for a case, or None above the budget."""
    minire = _reference()
    counter = [0]

    def tracer(frame, event, arg):
        counter[0] += 1
        if counter[0] > CALL_BUDGET:
            raise _Budget
        return None
    outcome = []
    sys.settrace(tracer)
    try:
        try:
            pattern = minire.compile(case['pattern'], flags_value(case['flags']))
        except minire.error:
            pattern = None
        if pattern is not None:
            for op in case['ops']:
                outcome.append(run_op(minire, pattern, op))
    except _Budget:
        return None, None
    finally:
        sys.settrace(None)
    return counter[0], outcome


def expected_for(case):
    try:
        pattern = re.compile(case['pattern'], flags_value(case['flags']))
    except re.error:
        return ['ERR', 'error']
    return [run_op(re, pattern, op) for op in case['ops']]


# -- random pattern generator ---------------------------------------------------------------------
class PatternGen:
    """Random patterns of the subset with a sampler that builds likely matching strings."""

    def __init__(self, rng, flags, size):
        self.rng = rng
        self.flags = flags
        self.size = size
        self.groups = 0
        self.closed = []
        self.letters = rng.choice(['ab', 'abc', 'ab', 'xyz', 'a-', 'ab ']) if 'I' not in flags else 'aB'

    def atom_chars(self, text):
        compiled = re.compile(text, flags_value(self.flags))
        return [char for char in sorted(set(POOL + self.letters + self.letters.upper())) if compiled.fullmatch(char)]

    def single(self):
        rng = self.rng
        roll = rng.random()
        if roll < 0.45:
            char = rng.choice(self.letters)
            if 'I' in self.flags and rng.random() < 0.5:
                char = char.swapcase()
            text = char if char not in '\\.^$*+?{}[]()| ' or char == ' ' else '\\' + char
        elif roll < 0.55:
            text = '.'
        elif roll < 0.65:
            text = rng.choice([r'\d', r'\w', r'\s', r'\D', r'\W', r'\S'])
        elif roll < 0.72:
            text = rng.choice([r'\.', r'\*', r'\(', r'\[', r'\\', r'\-', r'\?', r'\n', r'\t', r'\x41', r'\x61',
                               r'\|', r'\{', r'\}', r'\$', r'\^', r'\+'])
        else:
            text = self.char_class()
        members = self.atom_chars(text)
        return text, (lambda rng, env, members=members: rng.choice(members) if members else '')

    def char_class(self):
        rng = self.rng
        parts = []
        if rng.random() < 0.15:
            parts.append(']')
        for _ in range(rng.randint(1, 3)):
            roll = rng.random()
            if roll < 0.35:
                parts.append(rng.choice((self.letters + self.letters.upper()).replace('-', '').replace(' ', '')))
            elif roll < 0.6:
                low = rng.choice('aAbx0')
                high = chr(ord(low) + rng.randint(0, 5))
                parts.append(f'{low}-{high}')
            elif roll < 0.8:
                parts.append(rng.choice([r'\d', r'\w', r'\s', r'\D', r'\W', r'\S']))
            else:
                parts.append(rng.choice([r'\]', r'\-', r'\\', r'\^', r'\n', r'\x20', '.', '*', '(', '$', '?', r'\b',
                                         r'\x41-\x43', 'Z-a']))
        if rng.random() < 0.15:
            parts.append('-')
        negated = '^' if rng.random() < 0.3 else ''
        return '[' + negated + ''.join(parts) + ']'

    def quantifier(self):
        rng = self.rng
        roll = rng.random()
        if roll < 0.3:
            text = '*'
        elif roll < 0.55:
            text = '+'
        elif roll < 0.75:
            text = '?'
        elif roll < 0.85:
            low = rng.randint(0, 3)
            text = '{%d}' % low
        elif roll < 0.92:
            low = rng.randint(0, 2)
            text = '{%d,}' % low
        else:
            low = rng.randint(0, 2)
            text = '{%d,%d}' % (low, low + rng.randint(0, 2))
        if rng.random() < 0.3:
            text += '?'
        return text

    @staticmethod
    def bounds(quantifier):
        body = quantifier.rstrip('?') if quantifier not in ('?',) else quantifier
        if quantifier.endswith('??'):
            body = '?'
        if body == '*':
            return 0, None
        if body == '+':
            return 1, None
        if body == '?':
            return 0, 1
        inner = body[1:-1]
        if ',' in inner:
            low, high = inner.split(',')
            return int(low), (int(high) if high else None)
        return int(inner), int(inner)

    def alternation(self, depth):
        rng = self.rng
        count = 1 if rng.random() < 0.6 or depth > 2 else rng.randint(2, 3)
        branches = [self.sequence(depth) for _ in range(count)]
        text = '|'.join(branch[0] for branch in branches)
        samplers = [branch[1] for branch in branches]
        return text, (lambda rng, env: rng.choice(samplers)(rng, env))

    def sequence(self, depth):
        rng = self.rng
        items = []
        length = rng.choice([0, 1, 1, 2, 2, 3, 4]) if depth else rng.randint(2, 6)
        for _ in range(length):
            if self.size <= 0:
                break
            self.size -= 1
            items.append(self.item(depth))
        text = ''.join(item[0] for item in items)
        samplers = [item[1] for item in items]
        return text, (lambda rng, env: ''.join(sampler(rng, env) for sampler in samplers))

    def item(self, depth):
        rng = self.rng
        roll = rng.random()
        if roll < 0.08:
            text = rng.choice(['^', '$', r'\b', r'\B', r'\A', r'\Z'])
            return text, (lambda rng, env, text=text: '\n' if text in '^$' and 'M' in self.flags and rng.random() < 0.3 else '')
        if roll < 0.18 and self.closed:
            number = rng.choice(self.closed)
            text, sampler = '\\%d' % number, (lambda rng, env, number=number: env.get(number, ''))
        elif roll < 0.38 and depth < 3:
            capturing = rng.random() < 0.7
            if capturing:
                self.groups += 1
                number = self.groups
            body_text, body_sampler = self.alternation(depth + 1)
            if capturing:
                self.closed.append(number)
                text = '(' + body_text + ')'

                def sampler(rng, env, number=number, body_sampler=body_sampler):
                    value = body_sampler(rng, env)
                    env[number] = value
                    return value
            else:
                text, sampler = '(?:' + body_text + ')', body_sampler
        else:
            text, sampler = self.single()
        if rng.random() < 0.4:
            quantifier = self.quantifier()
            low, high = self.bounds(quantifier)
            top = low + rng.randint(0, 2) if high is None else rng.randint(low, high)

            def repeated(rng, env, sampler=sampler, low=low, top=top):
                return ''.join(sampler(rng, env) for _ in range(rng.randint(low, max(low, top))))
            return text + quantifier, repeated
        return text, sampler


def random_flags(rng):
    flags = ''
    for name, chance in (('I', 0.15), ('M', 0.15), ('S', 0.1)):
        if rng.random() < chance:
            flags += name
    return flags


def mutate(rng, text):
    text = list(text)
    for _ in range(rng.choice([0, 0, 1, 1, 2])):
        roll = rng.random()
        position = rng.randint(0, len(text))
        if roll < 0.4:
            text.insert(position, rng.choice(POOL))
        elif text and roll < 0.7:
            del text[min(position, len(text) - 1)]
        elif text:
            text[min(position, len(text) - 1)] = rng.choice(POOL)
    return ''.join(text)


def subjects_for(rng, sampler, letters, count):
    subjects = []
    for index in range(count):
        if index % 3 != 2:
            value = sampler(rng, {})
            if rng.random() < 0.5:
                value = mutate(rng, value)
            if rng.random() < 0.4:
                value = ''.join(rng.choice(letters + ' -') for _ in range(rng.randint(0, 3))) + value
            if rng.random() < 0.4:
                value = value + sampler(rng, {})
        else:
            alphabet = letters + letters.upper() + '\n -.'
            value = ''.join(rng.choice(alphabet) for _ in range(rng.randint(0, 12)))
        subjects.append(value[:40])
    return subjects


def random_template(rng, groups):
    parts = []
    for _ in range(rng.randint(1, 4)):
        roll = rng.random()
        if roll < 0.3:
            parts.append(rng.choice(['<', '>', 'x', '-', '', 'ab']))
        elif roll < 0.55 and groups:
            parts.append('\\%d' % rng.randint(1, groups))
        elif roll < 0.8:
            parts.append('\\g<%d>' % rng.randint(0, groups))
        else:
            parts.append(rng.choice(['\\\\', '\\n', '\\&', '\\t', '\\-']))
    return ''.join(parts)


def random_ops(rng, subjects, groups):
    ops = []
    for subject in subjects:
        for kind in rng.sample(['search', 'match', 'fullmatch', 'findall', 'finditer', 'search', 'sub', 'split'], 4):
            op = {'op': kind, 's': subject}
            if kind in ('search', 'match', 'fullmatch', 'findall', 'finditer') and rng.random() < 0.15:
                op['pos'] = rng.randint(-1, len(subject) + 1)
                if rng.random() < 0.6:
                    op['endpos'] = rng.randint(op['pos'], len(subject) + 2)
            if kind == 'sub':
                if rng.random() < 0.2:
                    op['call'] = rng.choice(sorted(CALLABLES))
                else:
                    op['repl'] = random_template(rng, groups)
                if rng.random() < 0.3:
                    op['count'] = rng.randint(1, 3)
                if rng.random() < 0.3:
                    op['op'] = 'subn'
            if kind == 'split' and rng.random() < 0.3:
                op['maxsplit'] = rng.randint(1, 3)
            ops.append(op)
    return ops


def random_case(rng, index):
    while True:
        flags = random_flags(rng)
        generator = PatternGen(rng, flags, rng.randint(4, 12))
        text, sampler = generator.alternation(0)
        try:
            re.compile(text, flags_value(flags))
        except re.error:
            continue
        subjects = subjects_for(rng, sampler, generator.letters, rng.randint(4, 6))
        case = {'name': f'random-pattern-{index:03d}', 'pattern': text, 'flags': flags,
                'ops': random_ops(rng, subjects, generator.groups)}
        cost, _ = reference_cost(case)
        if cost is not None:
            return case


# -- hand-picked cases ----------------------------------------------------------------------------
def _ops(subjects, kinds=('search', 'match', 'fullmatch', 'findall', 'finditer')):
    return [{'op': kind, 's': subject} for subject in subjects for kind in kinds]


HAND = [
    # name, pattern, flags, ops
    ('backtrack-into-alternation-groups', r'(a|ab)(c|bcd)(d*)', '', _ops(['abcd', 'abcdd', 'acd', 'xabcd'])),
    ('backtrack-into-repeated-group', r'(ab|a)*b', '', _ops(['abab', 'aab', 'ababb', 'ab'])),
    ('nested-star-groups', r'((a*)b)*c', '', _ops(['aabbc', 'abaabc', 'c', 'bbbc', 'aabac'])),
    ('star-of-star-group', r'(a*)*', '', _ops(['', 'aa', 'baa', 'aab'])),
    ('plus-of-star-group', r'(a*)+b', '', _ops(['b', 'aab', 'aac', 'caab'])),
    ('empty-branch-star', r'(a|)*', '', _ops(['aa', '', 'ba', 'aab'])),
    ('empty-branch-lazy-plus', r'(a|)+?b', '', _ops(['aab', 'b', 'ab', 'aaxb'])),
    ('optional-group-minimum-three', r'(a?){3,}', '', _ops(['aa', 'aaaa', '', 'b'])),
    ('optional-group-exact', r'(a?){2}b', '', _ops(['ab', 'aab', 'b', 'aaab'])),
    ('empty-group-repeat', r'(?:a|())*', '', _ops(['aa', '', 'ba'])),
    ('lazy-empty-alternative-captures', r'(?:(a)|())*?b', '', _ops(['ab', 'aab', 'b', 'cab'])),
    ('kept-capture-from-earlier-iteration', r'(?:(a)|b)*', '', _ops(['ab', 'ba', 'abb', 'bab', ''])),
    ('two-level-captures', r'((a)|b)+', '', _ops(['ab', 'ba', 'aba', 'bb'])),
    ('backref-unmatched-group', r'(a)?\1b', '', _ops(['b', 'aab', 'ab', 'xaab'])),
    ('backref-in-other-branch', r'(?:(a)|b\1)+', '', _ops(['aba', 'ba', 'abab', 'abaa'])),
    ('backref-repeated', r'(a|b)\1*c', '', _ops(['aaac', 'abc', 'bbbc', 'c', 'bac'])),
    ('backref-to-lazy-group', r'(a+?)\1', '', _ops(['aaaa', 'aaa', 'a', 'baab'])),
    ('backref-ignorecase', r'(ab)\1', 'I', _ops(['abAB', 'ABab', 'aBaB', 'abac'])),
    ('backref-to-empty-group', r'(b*)a\1a', '', _ops(['aa', 'baba', 'bbabba', 'bab'])),
    ('lazy-vs-greedy-split', r'(a+?)(a*)', '', _ops(['aaa', 'a', 'baa'])),
    ('lazy-lazy-anchored', r'(a*?)(a*?)$', '', _ops(['aaa', '', 'aa\n'])),
    ('lazy-group-comma', r'(.*?),(.*)', '', _ops(['a,b,c', ',', 'ab', 'x,,y'])),
    ('lazy-bounded-repeat', r'(ab){1,3}?(ab)*', '', _ops(['ababab', 'ab', 'abab', 'aab'])),
    ('lazy-question-group', r'(a)??(a)', '', _ops(['a', 'aa', 'ba'])),
    ('fullmatch-needs-backtracking', r'a|ab', '', _ops(['ab', 'a', 'abb'])),
    ('fullmatch-lazy-groups', r'(a+?)(a*?)', '', _ops(['aaa', 'a', ''])),
    ('dollar-before-final-newline', r'a$', '', _ops(['a\n', 'a\n\n', 'ba', 'a\nb'])),
    ('dollar-multiline', r'^\w+$', 'M', _ops(['ab\ncd\n', '\nab', 'a b\nc', ''])),
    ('caret-multiline-after-newline', r'^b', 'M', _ops(['a\nb', 'b\nb', 'ab', '\r\nb'])),
    ('backslash-z-vs-dollar', r'a\Z|b$', '', _ops(['a\n', 'b\n', 'a', 'ab\n'])),
    ('backslash-a-multiline', r'\Aa|^b', 'M', _ops(['a', 'b', 'x\nb', 'x\na'])),
    ('word-boundaries', r'\b\w+\b', '', _ops(['ab cd', ' x ', '', '-_-'])),
    ('non-boundary-empty-subject', r'\B', '', _ops(['', 'ab', ' ', 'a b'])),
    ('boundary-findall', r'\b', '', _ops(['a b', 'ab', '', ' '])),
    ('dot-and-newline', r'a.c', '', _ops(['a\nc', 'abc', 'a\rc'])),
    ('dotall', r'a.c', 'S', _ops(['a\nc', 'abc'])),
    ('ignorecase-class-range', r'[Z-a]+', 'I', _ops(['zZaA[_', 'bB', '^`'])),
    ('ignorecase-negated-class', r'[^a]+', 'I', _ops(['aAbB', 'bA', 'Ab'])),
    ('whitespace-class', r'\s+', '', _ops([' \t\n\x0b\x0c\r\x1c\x1d\x1e\x1f', 'a\x1cb', '\x1b\x1a'])),
    ('nonwhitespace-class', r'\S+', '', _ops(['a\x1cb c', '\x1f\x1e'])),
    ('class-literals', r'[]a]+|[^]a]', '', _ops([']a]', 'b', ']'])),
    ('class-dash-ends', r'[a-]+[-b]', '', _ops(['a-b', '--', 'ab'])),
    ('class-backspace-and-specials', r'[\b.*($?|]+', '', _ops(['\x08.*', '($?|', 'ab'])),
    ('class-hex-range', r'[\x41-\x43\d]+', '', _ops(['ABC12D', 'abc'])),
    ('escaped-specials', r'\.\*\(\[\\\-\?\|\{\}\$\^\+', '', _ops(['.*([\\-?|{}$^+', '.*'])),
    ('zero-repeat', r'a{0}b(c){0}', '', _ops(['b', 'ab', 'cb'])),
    ('empty-groups', r'()(?:)|', '', _ops(['', 'a'])),
    ('repeat-empty-noncapturing', r'(?:)*a', '', _ops(['a', 'ba'])),
    ('repeat-boundary-group', r'(?:\b)*a', '', _ops(['a', ' a'])),
    ('bounded-greedy-lazy', r'a{2,3}?', '', _ops(['aaaa', 'aaaaa', 'a'])),
    ('bounded-open', r'(ab){2,}', '', _ops(['ababab', 'ab', 'abababa'])),
    ('alternation-empty-first', r'|a', '', _ops(['a', 'b'])),
    ('findall-lazy-question', r'a??', '', _ops(['a', 'aa', 'ba'])),
    ('findall-groups-unset', r'(a)|b', '', _ops(['abc', 'bab'])),
    ('findall-two-groups', r'(a)(b)?', '', _ops(['aab', 'ab', 'b'])),
    ('nested-quantifier-backtracking', r'(?:a+)+b', '', _ops(['aaaaaaaaaaab', 'aaaaaaaaac'])),
    ('alternation-in-star-backtracking', r'(a|aa)*c', '', _ops(['aaaaaaac', 'aaaaaaab'])),
    ('nested-optional-groups', r'((a)?(b)?)*c', '', _ops(['abc', 'bac', 'c', 'aac'])),
    ('group-inside-lazy-star', r'(?:(\w)\1)*?x', '', _ops(['aabbx', 'abx', 'x', 'aax'])),
]

SUB_CASES = [
    ('sub-empty-matches', r'x*', ['abxd', '', 'xx', 'axxb'], ['-', '\\g<0>|']),
    ('sub-star-adjacent', r'a*', ['baac', 'aaa', 'b'], ['-', '<\\g<0>>']),
    ('sub-boundary', r'\b', ['a b', 'ab', ''], ['|']),
    ('sub-group-templates', r'(a)|(b)', ['abc', 'ccc'], ['[\\1\\2]', '\\g<2>\\g<1>', '\\\\\\1', '\\n\\&\\t']),
    ('sub-two-digit-group', r'(a)(b)(c)(d)(e)(f)(g)(h)(i)(j)', ['abcdefghijk'], ['\\10\\1', '\\g<10>0', '\\g<010>']),
    ('sub-control-escapes', r'b', ['abc'], ['\\a\\b\\f\\v\\r', '\\-\\%\\ ']),
    ('sub-count', r'a|', ['aaba', 'bb'], ['x']),
    ('sub-lazy-groups', r'(a+?)(b*?)', ['aabb', 'ab ab'], ['<\\2\\1>']),
]

SPLIT_CASES = [
    ('split-empty-matches', r'x*', ['axbc', '', 'xax', 'abc']),
    ('split-with-groups', r'(a)|b', ['xaybz', 'ab', 'ba']),
    ('split-boundary', r'\b', ['a b', 'ab cd', '']),
    ('split-nested-groups', r'((,)|;)\s*', ['a, b;c,  d', ';', 'abc']),
    ('split-empty-alternative', r'-|', ['a-b', '--', '']),
]

TEMPLATE_ERRORS = [
    ('template-trailing-backslash', r'(a)', 'x\\'),
    ('template-bad-group-number', r'(a)', '\\2'),
    ('template-bad-group-number-no-match', r'(z)', '\\g<2>'),
    ('template-unknown-letter-escape', r'a', '\\q'),
    ('template-g-without-bracket', r'(a)', '\\g1'),
    ('template-unterminated-g', r'(a)', '\\g<1'),
    ('template-empty-g', r'(a)', '\\g<>'),
    ('template-two-digit-too-large', r'(a)', '\\12'),
]

ERROR_PATTERNS = [
    '*a', 'a|+', '(?:*)', '(*)', '^*', '$+', r'\b+', r'\B?', r'\A*', r'\Z{2}', '+', '{2}', 'a(|?)',
    'a**', 'a+?+', 'a{2}*', 'a?{2}', 'a*??', 'a??*', '(a)+*', 'a{1,2}{3}',
    'a{3,2}', '(a){5,1}',
    ')', 'a)', '(a))', '(a', '((a)', '(?:a', 'a|(b',
    '[abc', '[]', '[^]', '[a', '[a-', '[z-a]', '[b-a]', r'[\d-z]', r'[a-\w]', r'[\x5a-\x41]',
    'a\\', r'\x4', r'\xg1', r'[\x4]', r'\q', r'\e', r'\g', r'\z', r'\y', r'\i', r'\C', r'\E', r'[\B]', r'[\A]',
    r'[\Z]', r'[\q]', r'[\g]',
    r'\1(a)', r'(a)\2', r'(a\1)', r'((a)\1)', r'(a)(b\2)', r'\3(a)(b)(c)',
]

VALID_EDGE = [
    'a{0}', '()', '(?:)', '|', '[]a]', '[^]a]', '[a-]', '[-a]', '(?:)*', '()*', r'(?:\b)*', '[.*($?|]', r'\-',
    'a{2}?', 'x{0,0}', r'[\b]', 'a|', '(|)', r'(a)\1*', r'[\x41-\x5a]', r'\x41\x0a', r'[\w\-]', r'a{1}{0}'[:4],
]


def _hand_cases(rng):
    cases = []
    for name, pattern, flags, ops in HAND:
        ops = [dict(op) for op in ops]
        extra = []
        for subject in sorted({op['s'] for op in ops})[:2]:
            noisy = mutate(rng, subject)
            extra += _ops([noisy, rng.choice(['', '-', 'x']) + subject + rng.choice(['', '-', 'b'])],
                          ('search', 'findall'))
        cases.append({'name': name, 'pattern': pattern, 'flags': flags, 'ops': ops + extra})
    for name, pattern, subjects, templates in SUB_CASES:
        ops = []
        for subject in subjects:
            for template in templates:
                ops.append({'op': 'sub', 'repl': template, 's': subject})
                ops.append({'op': 'subn', 'repl': template, 's': subject, 'count': rng.randint(1, 3)})
            ops.append({'op': 'sub', 'call': rng.choice(sorted(CALLABLES)), 's': subject})
            ops.append({'op': 'expand', 'repl': templates[0], 's': subject})
        cases.append({'name': name, 'pattern': pattern, 'flags': '', 'ops': ops})
    for name, pattern, subjects in SPLIT_CASES:
        ops = []
        for subject in subjects + [mutate(rng, subjects[0])]:
            ops.append({'op': 'split', 's': subject})
            ops.append({'op': 'split', 's': subject, 'maxsplit': rng.randint(1, 2)})
            ops.append({'op': 'findall', 's': subject})
        cases.append({'name': name, 'pattern': pattern, 'flags': '', 'ops': ops})
    for name, pattern, template in TEMPLATE_ERRORS:
        cases.append({'name': name, 'pattern': pattern, 'flags': '',
                      'ops': [{'op': 'sub', 'repl': template, 's': 'abc'}, {'op': 'subn', 'repl': template, 's': 'b'},
                              {'op': 'expand', 'repl': template, 's': 'a'}]})
    for index, pattern in enumerate(ERROR_PATTERNS):
        cases.append({'name': f'invalid-pattern-{index:02d}', 'pattern': pattern, 'flags': '',
                      'ops': [{'op': 'search', 's': 'abc'}]})
    for index, pattern in enumerate(VALID_EDGE):
        subjects = ['', 'a', 'ab]-', '\x08a.b', 'AZ\n', rng.choice(['xa', 'a-a', ']]'])]
        cases.append({'name': f'valid-edge-pattern-{index:02d}', 'pattern': pattern, 'flags': '',
                      'ops': _ops(subjects, ('search', 'findall', 'fullmatch'))})
    # pos / endpos handling
    pos_ops = []
    for pattern_ops in (('^a', 'ba'), (r'\ba', 'ba'), (r'a$', 'ab'), (r'\Ba', 'ba'), (r'a\Z', 'aab'), ('', 'abc')):
        pattern, subject = pattern_ops
        for pos, endpos in ((1, None), (0, 1), (-5, 99), (2, 1), (1, 2), (3, 3)):
            kinds = ['search', 'findall', 'finditer'] if endpos is not None and endpos < pos else \
                ['search', 'match', 'fullmatch', 'findall']
            op = {'op': rng.choice(kinds), 's': subject, 'pos': pos}
            if endpos is not None:
                op['endpos'] = endpos
            pos_ops.append((pattern, op))
    for index in range(0, len(pos_ops), 6):
        pattern = pos_ops[index][0]
        cases.append({'name': f'pos-endpos-{index // 6}', 'pattern': pattern, 'flags': 'M' if index == 0 else '',
                      'ops': [op for _, op in pos_ops[index:index + 6]]})
    cases.append({'name': 'group-index-access', 'pattern': r'(a)(b)?', 'flags': '',
                  'ops': [{'op': 'group-index', 's': 'xa', 'args': args} for args in
                          ([], [0], [1], [2], [1, 2, 0], [3], [-1])]})
    cases.append({'name': 'module-level-functions', 'pattern': 'a', 'flags': '',
                  'ops': [{'op': 'module', 'fn': 'search', 'p': r'(b+)', 's': 'abbc'},
                          {'op': 'module', 'fn': 'match', 'p': 'B', 's': 'bc', 'flags': 'I'},
                          {'op': 'module', 'fn': 'fullmatch', 'p': r'.+', 's': 'a\nb', 'flags': 'S'},
                          {'op': 'module', 'fn': 'findall', 'p': r'^\w', 's': 'a\nb', 'flags': 'M'},
                          {'op': 'module', 'fn': 'sub', 'p': r'(\w)', 'repl': r'\1\1', 's': 'ab c', 'count': 2},
                          {'op': 'module', 'fn': 'split', 'p': r'\s', 's': 'a b c', 'maxsplit': 1},
                          {'op': 'module', 'fn': 'search', 'p': 'a**', 's': 'a'}]})
    return cases


def _long_text(rng, size):
    words = []
    length = 0
    while length < size:
        roll = rng.random()
        if roll < 0.05:
            word = '%s@%s.org' % (''.join(rng.choice('abcxyz') for _ in range(rng.randint(2, 6))),
                                  ''.join(rng.choice('mnop') for _ in range(rng.randint(2, 5))))
        elif roll < 0.1:
            word = '%03d-%04d' % (rng.randint(0, 999), rng.randint(0, 9999))
        else:
            word = ''.join(rng.choice('abcdefghij') for _ in range(rng.randint(1, 9)))
        separator = rng.choice([' ', ' ', ' ', ', ', '; ', '\n', '  ', '\t'])
        words.append(word + separator)
        length += len(word) + len(separator)
    return ''.join(words)


def _long_cases(rng):
    text = _long_text(rng, rng.randint(15000, 20000))
    target = 'zq%d@target.com' % rng.randint(10, 99)
    cut = rng.randint(len(text) - 500, len(text) - 10)
    with_email = text[:cut] + ' ' + target + ' ' + text[cut:]
    run = 'a' * rng.randint(15000, 19000)
    return [
        {'name': 'long-findall-words', 'pattern': r'\w+', 'flags': '',
         'ops': [{'op': 'findall', 's': text}, {'op': 'split', 's': text[:3000], 'maxsplit': 50}]},
        {'name': 'long-search-email', 'pattern': r'[a-z0-9]+@[a-z]+\.com', 'flags': '',
         'ops': [{'op': 'search', 's': with_email}, {'op': 'search', 's': text}]},
        {'name': 'long-sub-whitespace', 'pattern': r'[ \t\n]+', 'flags': '',
         'ops': [{'op': 'subn', 'repl': ' ', 's': text}]},
        {'name': 'long-split-separators', 'pattern': r'[,;]\s*', 'flags': '', 'ops': [{'op': 'split', 's': text}]},
        {'name': 'long-greedy-run', 'pattern': r'a*b|a+', 'flags': '',
         'ops': [{'op': 'match', 's': run + 'b'}, {'op': 'fullmatch', 's': run}, {'op': 'findall', 's': run}]},
        {'name': 'long-lazy-run', 'pattern': r'a*?b', 'flags': '', 'ops': [{'op': 'match', 's': run + 'b'}]},
        {'name': 'long-dot-star', 'pattern': r'.*x$', 'flags': 'M',
         'ops': [{'op': 'match', 's': run + 'x\n' + run}, {'op': 'findall', 's': 'ax\n' * 3000}]},
        {'name': 'long-phone-numbers', 'pattern': r'(\d{3})-(\d{4})', 'flags': '',
         'ops': [{'op': 'findall', 's': text}, {'op': 'sub', 'repl': r'\2/\1', 's': text}]},
        {'name': 'long-word-starts', 'pattern': r'\b\w', 'flags': 'I', 'ops': [{'op': 'findall', 's': text}]},
        {'name': 'long-bounded-classes', 'pattern': r'[a-j]{8,}?[^a-j]', 'flags': '',
         'ops': [{'op': 'findall', 's': text}]},
    ]


def _error_injections(rng, count):
    cases = []
    attempts = 0
    while len(cases) < count and attempts < 1000:
        attempts += 1
        generator = PatternGen(rng, '', rng.randint(3, 7))
        text, _ = generator.alternation(0)
        kind = rng.choice(['multiple', 'nothing', 'paren-open', 'paren-close', 'escape', 'range', 'minmax',
                           'backref', 'class'])
        position = rng.randint(0, len(text))
        if kind == 'multiple':
            text = text + rng.choice(['a', '(b)', '[ab]', '.']) + rng.choice(['*', '+', '?', '{2}']) + \
                rng.choice(['*', '{1,2}', '??*', '+?+'])
        elif kind == 'nothing':
            text = rng.choice(['', '(', '(?:', 'a|']) + rng.choice(['*', '+', '?', '{3}', '{1,}']) + text
        elif kind == 'paren-open':
            text = text[:position] + '(' + text[position:]
        elif kind == 'paren-close':
            text = text + ')' + rng.choice(['', 'a', '(b)'])
        elif kind == 'escape':
            text = text + '\\' + rng.choice('qeygijklmopzCEFGHIJKLMOPQRTVXY')
        elif kind == 'range':
            text = text + '[' + rng.choice(['z-a', 'b-a', '9-0', r'\d-a', r'a-\s', r'\w-\W']) + ']'
        elif kind == 'minmax':
            high = rng.randint(0, 4)
            text = text + 'a{%d,%d}' % (high + rng.randint(1, 3), high)
        elif kind == 'backref':
            text = text + '\\%d' % (generator.groups + rng.randint(1, 3)) if generator.groups < 7 else text + '('
        else:
            text = text + rng.choice(['[', '[^', '[ab', '[a-', '[]'])
        try:
            re.compile(text)
        except re.error:
            cases.append({'name': f'invalid-random-{len(cases):02d}', 'pattern': text, 'flags': '',
                          'ops': [{'op': 'search', 's': 'abc'}]})
    return cases


def _check_shared_block():
    marker_start, marker_end = '# -- shared observation encoding', '# -- end of shared encoding'
    blocks = []
    for path in (HERE / 'check.py', HERE / 'driver.py'):
        text = path.read_text()
        blocks.append(text[text.index(marker_start):text.index(marker_end)])
    if blocks[0] != blocks[1]:
        raise RuntimeError('regex-engine: driver.py and check.py disagree on the shared encoding')


RANDOM_CASES = 150


def build(rng):
    _check_shared_block()
    cases = _hand_cases(rng) + _long_cases(rng) + _error_injections(rng, 25)
    cases += [random_case(rng, index) for index in range(RANDOM_CASES)]
    expected = {}
    for case in cases:
        expected[case['name']] = expected_for(case)
    return cases, expected, {}


def compare(case, observation, expected):
    if not isinstance(observation, dict):
        return 'harness: malformed observation'
    if 'crash' in observation:
        return 'crash: ' + str(observation['crash'])[-200:]
    if observation.get('preloaded'):
        return 'isolation: blocked modules were already loaded'
    if observation.get('banned'):
        return 'isolation: blocked module imported: ' + ', '.join(map(str, observation['banned']))[:100]
    if 'import_error' in observation:
        return 'import: ' + str(observation['import_error'])
    outcome = observation.get('outcome')
    if expected == ['ERR', 'error']:
        if outcome == expected:
            return None
        if isinstance(outcome, list) and outcome[:1] == ['ERR']:
            return f'invalid pattern: raised {outcome[1]} instead of minire.error'
        return 'invalid pattern: compile accepted an invalid pattern'
    if not isinstance(outcome, list) or (outcome[:1] == ['ERR'] and len(outcome) == 2 and isinstance(outcome[1], str)):
        return f'compile: valid pattern rejected ({outcome!r:.80})'
    if len(outcome) != len(expected):
        return 'harness: wrong number of results'
    for index, (op, got, want) in enumerate(zip(case['ops'], outcome, expected)):
        if got != want:
            kind = op['op'] if op['op'] != 'module' else 'module-' + op['fn']
            if isinstance(want, list) and want[:1] == ['ERR'] and want[1] == 'error':
                return f'{kind}: invalid template not rejected (operation {index + 1})'
            return f'{kind}: wrong result in operation {index + 1} of {len(expected)}, got {got!r:.120}'
    return None
