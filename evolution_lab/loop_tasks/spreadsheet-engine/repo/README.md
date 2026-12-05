# sheet

A small spreadsheet engine in pure Python (standard library only).

```
sheet/
  refs.py      cell addresses (complete)
  values.py    cell values, errors, number display (partial)
  formula.py   formula tokenizer and parser (partial: numbers, plain references, + - * /, SUM)
  engine.py    the Sheet class (draft: recomputes everything recursively on every read)
tests/         pytest examples
```

The task statement is the specification. Run the tests with `python -m pytest -q`.
