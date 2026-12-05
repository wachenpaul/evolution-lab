# minire

A small backtracking regular expression engine in pure Python. It implements a subset of Python's `re`
syntax and must give exactly the same results as `re` for that subset (see the task statement for the full
specification). It must not use `re` or its internals.

## Layout

- `minire/__init__.py`: public API (`compile`, `search`, `match`, `fullmatch`, `findall`, `finditer`, `sub`,
  `subn`, `split`, flags, `error`)
- `minire/lexer.py`: character source used by the parser
- `minire/parser.py`: pattern text -> syntax tree
- `minire/matcher.py`: matching engine
- `minire/pattern.py`: `Pattern` and `Match` objects, scanning, templates
- `scripts/run_isolated.py`: smoke test in a process where `re` cannot be imported
- `tests/`: examples (`python -m pytest -q`)

## Status

- Parser: literals, `.`, simple classes, groups, alternation, greedy `* + ?`. Missing: `{m,n}`, lazy
  quantifiers, backreferences, `\b \B \A \Z`, `\xhh`, escapes inside classes, most error checks.
- Matcher: a first non-backtracking draft; needs to be replaced.
- `sub`, `subn`, `split`, `expand`: not implemented.
