# minisql

A small in-memory SQL engine in pure Python (standard library only).

```
minisql/
  tokenizer.py   SQL text -> tokens (complete)
  nodes.py       syntax tree classes
  parser.py      tokens -> syntax tree (partial)
  planner.py     name resolution and validation (missing)
  executor.py    runs SELECT plans (toy: one table, no NULL logic)
  database.py    catalog, CREATE/INSERT/... statements
  cli.py         python -m minisql SCRIPT
tests/           pytest examples
```

The task statement is the specification of the supported SQL subset. Run the tests with
`python -m pytest -q`.
