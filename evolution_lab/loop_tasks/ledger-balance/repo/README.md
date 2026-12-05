# plainledger

A small plain-text double-entry accounting tool: it reads a journal file (and the files it includes) and prints a
balance report or a register.

```
python -m plainledger -f examples/household.journal balance --depth 2
python -m plainledger -f examples/household.journal register Assets --begin 2024-01-05
```

The package is unfinished. The full specification of the journal format, the reports and the error messages is
in the task statement. Run the tests with `python -m pytest -q tests`.
