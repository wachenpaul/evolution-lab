# minire: a backtracking regular expression engine

The repository contains `minire`, an unfinished regular expression engine. Finish it. It must implement the
subset of Python's regular expression syntax described below with **exactly** the results of Python 3.13's `re`
module: the same match spans, the same group values, the same lists from `findall` and `split`, the same strings
from `sub`, and an error for the same invalid patterns. Where this text does not settle a detail of the subset,
Python 3.13's `re` documentation and behaviour decide.

The hidden evaluation compares your engine with `re` on several hundred cases: hand-picked edge cases and
randomly generated patterns of the subset (nested groups and quantifiers, alternations with empty branches,
backreferences, all flags) with subjects that are generated to match, nearly match or not match.

## Restrictions

- The evaluation imports your package in a fresh `python -I -S` process in which the modules `re`, `_sre`,
  `sre_compile`, `sre_parse` and `sre_constants` (and `regex`) cannot be imported. Every module that imports
  `re` internally fails to import there as well, for example `json`, `dataclasses`, `string`, `textwrap`,
  `argparse`, `inspect`, `ast`, `pathlib`, `traceback`, `calendar` and `fractions`. Modules such as `sys`,
  `functools`, `itertools`, `collections`, `enum`, `typing` and `unicodedata` are fine. A case fails if any of
  the blocked modules ends up in `sys.modules`. `python scripts/run_isolated.py` runs a smoke test under the same
  conditions.
- Subjects and patterns contain only ASCII characters (code points 0 to 127). Behaviour for other characters is
  not tested.
- Subjects in hidden cases have at most 40 characters, except in cases where every quantifier of the pattern
  applies directly to a single-character item (a literal, `.`, a category escape such as `\w`, or a class); there
  subjects have up to 20,000 characters and your engine must not run into Python's recursion limit. Random
  patterns are limited so that a plain backtracking matcher needs at most about 10^5 elementary steps per case.
  A case (one pattern, about 20 operations) has 20 seconds.

## API (`import minire`)

- `minire.compile(pattern, flags=0)` returns a `Pattern`. Flags: `minire.IGNORECASE` (`minire.I`, value 2),
  `minire.MULTILINE` (`minire.M`, 8), `minire.DOTALL` (`minire.S`, 16), combined with `|`.
- `Pattern` attributes `pattern`, `flags`, `groups` (number of capturing groups), and the methods
  - `search(string, pos=0, endpos=None)`, `match(string, pos=0, endpos=None)`,
    `fullmatch(string, pos=0, endpos=None)`: a `Match` or `None`;
  - `findall(string, pos=0, endpos=None)`, `finditer(string, pos=0, endpos=None)`;
  - `sub(repl, string, count=0)`, `subn(repl, string, count=0)` (returns `(new_string, number_of_subs)`),
    `split(string, maxsplit=0)`.
- Module-level shortcuts with Python's signatures: `search(pattern, string, flags=0)`, `match`, `fullmatch`,
  `findall`, `finditer`, `sub(pattern, repl, string, count=0, flags=0)`, `subn`,
  `split(pattern, string, maxsplit=0, flags=0)`.
- `Match`: `group(*indices)` (no argument means group 0; several arguments give a tuple), `m[index]`,
  `groups(default=None)`, `span(index=0)`, `start(index=0)`, `end(index=0)`, `expand(template)`, attributes
  `string`, `re`, `pos`, `endpos`. Groups are addressed by number only (0 is the whole match). A group that did
  not take part in the match has the value `None` (or `default` in `groups`) and the span `(-1, -1)`. A group
  number that is not an integer between 0 and `groups` raises `IndexError`.
- `minire.error`: the exception (a subclass of `Exception`) raised for every invalid pattern and template.

## Pattern syntax

| Syntax | Meaning |
| --- | --- |
| any character except `\ . ^ $ * + ? { [ ( ) |` | itself |
| `.` | any character except `\n` (any character with DOTALL) |
| `\d` `\w` `\s` | ASCII digit `[0-9]`; word character `[a-zA-Z0-9_]`; whitespace: space, `\t \n \v \f \r` and the four separators `\x1c \x1d \x1e \x1f` (exactly the ASCII characters for which `str.isspace()` is true) |
| `\D` `\W` `\S` | the complements of `\d` `\w` `\s` |
| `\n` `\t` `\r` `\f` `\v` | newline, tab, carriage return, form feed, vertical tab |
| `\xhh` | the character with that hexadecimal code; exactly two hex digits must follow |
| `\` + punctuation, space or other non-alphanumeric character | that character literally, e.g. `\.` `\*` `\\` `\-` |
| `[...]`, `[^...]` | character class / negated class (see below) |
| `^` | start of the string; with MULTILINE also right after every `\n` |
| `$` | end of the string, or just before a `\n` that is the last character; with MULTILINE also before every `\n` |
| `\A` `\Z` | start / end of the string only (flags do not matter) |
| `\b` `\B` | word boundary / not a word boundary (see below) |
| `(...)` | capturing group, numbered 1, 2, ... by the position of its opening parenthesis |
| `(?:...)` | non-capturing group |
| `a|b` | alternation, lowest precedence; branches may be empty, e.g. `a|`, `(|b)` |
| `*` `+` `?` `{m}` `{m,}` `{m,n}` | greedy quantifiers: 0+, 1+, 0-1, exactly m, at least m, m to n times |
| quantifier followed by `?` | the lazy version, e.g. `*?`, `{2,5}?` |
| `\1` ... `\9` | backreference: the exact text that group N currently holds (case-insensitive with IGNORECASE) |

Character classes: `]` right after `[` or `[^` is a literal; `-` is a range between two single characters
(`[a-f]`, `[\x41-\x5a]`, `[Z-a]`) and a literal when it is first or last; inside a class `\d \w \s \D \W \S` add
their sets, `\b` is the backspace character `\x08`, `\n \t \r \f \v \xhh` and escaped non-alphanumerics are
literals; all other characters, including `. * ( $ ? |`, are literal. A negated class matches every character
not in the set (including `\n`).

Outside the subset (never tested, any behaviour is fine): an unescaped `{` that does not start a valid
quantifier, unescaped `}` or `]` outside a class, `{,n}`, possessive quantifiers such as `*+`, octal escapes and
`\0`, a backreference digit followed by another digit, digits escaped inside a class, an unescaped `[` inside a
class, the doubled class operators `--`, `&&`, `~~`, `||` inside a class, `(?` followed by anything but `:`,
named groups, lookarounds, inline flags, `\a`, `\u`, `\U`, `\N`, and bytes patterns.

## Matching semantics

Matching is backtracking in a fixed priority order, like Python's engine:

- Alternation tries branches left to right; a sequence matches its items left to right. The first successful
  path in priority order is the match, not the longest one: `(a|ab)(c|bcd)(d*)` against `abcd` gives the groups
  `('a', 'bcd', '')`.
- A greedy quantifier first tries as many iterations as possible and then gives them back one at a time; a lazy
  one first tries as few as possible and then adds one at a time. Backtracking can re-enter a group or an
  alternation that already matched and try its other choices.
- A group's value is the text of its most recent match on the successful path. Inside a repeated subpattern a
  group keeps the value from the last iteration in which it matched, even if later iterations did not use it:
  `(?:(a)|b)*` against `ab` gives group 1 `'a'`. When the matcher backtracks over a group, its previous value is
  restored.
- A backreference to a group that has no value fails. A backreference to a group that is defined later in the
  pattern or is still open at that point is an error.
- Empty iterations. A quantified subpattern that is not a single-character item works with these rules
  (`n` = number of iterations done so far in the current instance of the quantifier, a new instance starts each
  time the quantified subpattern is entered from outside, e.g. in each iteration of an enclosing quantifier):
  - while `n < m` (the minimum), another iteration is required; if it cannot match, this path fails;
  - otherwise another iteration is attempted only if `n` is below the maximum and the current position differs
    from the position at which the most recent iteration with `n >= m` (in this instance) began; if no such
    iteration happened yet, the attempt is allowed;
  - greedy: that attempt comes first and the rest of the pattern second; lazy: the rest of the pattern first.
  An iteration may match the empty string, and its captures count. Examples: `(a|)*` against `aa` gives group 1
  `''`; `(a?){3,}` against `aa` gives `''`; `(a|)+?b` against `aab` gives `'a'`.

Flags:

- IGNORECASE: a letter matches both of its cases. A class first gets the other case of every letter it
  contains and is then negated if it starts with `^`: `[^a]` with IGNORECASE matches neither `a` nor `A`;
  `[Z-a]` with IGNORECASE also matches `z` and `A`. Backreferences compare case-insensitively.
- MULTILINE changes `^` and `$` as in the table; DOTALL lets `.` match `\n`.

Word boundaries: `\b` matches where exactly one of the characters before and after the position is a word
character (a missing character counts as non-word); `\B` matches where both or neither are. Neither matches
anything when the searched part of the subject is empty (`endpos == 0`, for example the empty string).

## pos and endpos

`pos` and `endpos` are clamped into `0..len(string)`; `endpos=None` means `len(string)`. If `endpos < pos`,
`search` returns `None` and `findall`/`finditer` find nothing (`match` and `fullmatch` with `endpos < pos` are not
tested). The subject behaves as if it ended at `endpos` (for `$`, `\Z`, `\b` and
for matching itself), but it does not start at `pos`: `^` (without MULTILINE) and `\A` match only at index 0,
and `\b`/`\B` and MULTILINE `^` look at the character before `pos`. `match` must match starting exactly at
`pos`. `fullmatch` must match from `pos` exactly to `endpos`; it takes the first path in priority order that
ends there, so `fullmatch('a|ab', 'ab')` matches. `Match.pos` and `Match.endpos` are the clamped values.

## Scanning: findall, finditer, sub, subn, split

All of them scan the subject from left to right (from `pos` for `findall`/`finditer`, from 0 for the others) the
same way: search for the next match from the current position; after a match the next search starts at its end.
If that match was empty, the next match may not be an empty match at the same position: the matcher backtracks
there for a non-empty match and, if there is none, continues at the next position. So empty matches are
allowed next to a previous non-empty match:

- `findall(r'a??', 'a')` → `['', 'a', '']`; `findall(r'\b', 'a b')` → `['', '', '', '']`
- `sub('x*', '-', 'abxd')` → `'-a-b--d-'`; `sub(r'a*', '-', 'baac')` → `'-b--c-'`
- `split('x*', 'axbc')` → `['', 'a', '', 'b', 'c', '']`

`findall` returns a list of strings when the pattern has no groups (the whole matches), of group-1 strings when
it has exactly one group, and of tuples of all groups otherwise; a group without a value is `''` here:
`findall(r'(a)|b', 'abc')` → `['a', '']`. `finditer` yields `Match` objects for the same matches.
`count` (sub/subn) and `maxsplit` (split) limit the number of matches used; 0 means no limit.
`split` returns the pieces between matches and, after each piece, the values of all groups of that match
(`None` for a group without value): `split(r'(a)|b', 'xaybz')` → `['x', 'a', 'y', None, 'z']`.

## Replacement templates (sub, subn, expand)

`repl` is either a function, called with each `Match` and returning the replacement string, or a template:

- `\1` ... `\99`: the text of that group (one digit, or two digits if a second digit follows directly);
  `\g<N>` with a decimal number N (leading zeros allowed, `\g<0>` is the whole match). A group without a value
  inserts `''`.
- `\\` is one backslash; `\n \t \r \f \v \a \b` are the control characters newline, tab, carriage return, form
  feed, vertical tab, bell `\x07` and backspace `\x08`.
- A backslash followed by any other ASCII letter is an error; a backslash followed by any other
  non-alphanumeric character is kept unchanged together with that character (`\&` stays `\&`).
- Errors: a trailing single backslash, a reference to a group number greater than `groups`, `\g` not followed
  by `<`, an unterminated `\g<...`, an empty name `\g<>`. A template is checked when
  `sub`/`subn`/`expand` is called, before any replacement, even if the pattern does not match at all.
- Outside the subset: `\0`, three-digit references and non-numeric names in `\g<...>`.

## Invalid patterns

`compile` (and every module-level function) raises `minire.error` for these patterns, and accepts every valid
pattern of the subset:

- a quantifier with nothing to repeat: at the start of the pattern or a group, after `|`, or after `^`, `$`,
  `\A`, `\Z`, `\b`, `\B` (e.g. `*a`, `a|+`, `(?:*)`, `^*`, `\b+`);
- a quantifier after a quantifier, other than the lazy `?` (e.g. `a**`, `a+?+`, `a{2}*`, `a?{2}`, `a*??`);
- `{m,n}` with `m > n`;
- an unbalanced parenthesis: `)` without an open group, or a group that is never closed;
- an unterminated class (`[abc`, `[]`, `[^]`), a range whose end is smaller than its start (`[z-a]`), a range
  with a class escape at either end (`[\d-z]`, `[a-\w]`);
- `\` at the end of the pattern; `\x` without two hex digits; a backslash followed by an ASCII letter that is
  not one of `d D w W s S b B A Z n t r f v x` (outside a class) or `d D w W s S b n t r f v x` (inside a class)
  and not one of the outside-the-subset escapes `a u U N`, e.g. `\q`, `\e`, `\g`, `\z`, `[\B]`, `[\A]`;
- a backreference to a group number that has not been opened yet, or to a group that is still open:
  `\1(a)`, `(a)\2`, `(a\1)`.
