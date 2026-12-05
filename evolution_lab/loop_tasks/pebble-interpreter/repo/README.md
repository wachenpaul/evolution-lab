# Pebble

Pebble is a small dynamically typed language with integers, strings, booleans, nil, lists, maps and
first-class functions. This repository holds its interpreter, written in Python with the standard library only.

```
python -m pebble examples/fizzbuzz.pb
```

```
pebble/
  lexer.py        source text -> tokens (complete)
  nodes.py        syntax tree classes
  parser.py       tokens -> syntax tree (partial, see TODO markers)
  interpreter.py  evaluator (first draft)
  runtime.py      values, text form, builtins (partial)
  errors.py       PebbleError: "line N: Kind: message"
tests/            pytest examples (python -m pytest -q)
examples/         sample programs
```

The language specification is the task statement.
