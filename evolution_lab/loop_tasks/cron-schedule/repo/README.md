# cronsched

Cron expression parsing and schedule computation: the next and previous matching times of an expression, plus a
small command line tool. See the task statement for the exact specification of the syntax, the error messages
and the search window.

```
python -m cronsched next '0 9 * * MON-FRI' --from 2024-01-05T10:00 -n 3
python -m cronsched prev '0 0 L * *' --from 2024-03-15T12:00
python -m cronsched check '0 0 ? * FRI#3'
```

## Layout

- `cronsched/fields.py`: field definitions (ranges, names, macros)
- `cronsched/parser.py`: expression parsing and validation
- `cronsched/schedule.py`: `next_times`, `prev_time`, `matches`
- `cronsched/cli.py`: command line interface
- `tests/`: examples (`python -m pytest -q`)

## Status

- Parser: numbers, names, ranges, steps and lists for 5 fields. Missing: seconds field, `?`, `L`, `W`, `#`, most
  macros, the specified error messages.
- Schedule: `next_times` checks every minute (far too slow for rare schedules) and always combines day-of-month
  and day-of-week with AND. `prev_time` is missing.
- CLI: only `next`.
