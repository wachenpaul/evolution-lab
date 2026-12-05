# cronsched: cron schedules

The repository contains `cronsched`, an unfinished library and command line tool for cron expressions. Finish
it so that it validates expressions exactly as specified below and computes the next and previous matching times.
The hidden evaluation checks several hundred cases: randomly generated expressions with random start times,
edge cases of every special form, schedules whose next match is decades away or that never match, the limits of
the calendar, and invalid expressions with their exact error messages. All times are naive (no time zones, no
daylight saving time) in the proleptic Gregorian calendar of Python's `datetime`.

## API (`import cronsched`)

- `cronsched.parse(expression)` validates an expression and returns a schedule object (any type you like). It
  raises `cronsched.CronError` for invalid expressions.
- `cronsched.next_times(expression, start, n=1)` returns a list with the first `n` matching times strictly after
  `start`, ascending, as strings `YYYY-MM-DDTHH:MM:SS` (always with seconds and a four-digit, zero-padded year,
  like `datetime.isoformat()`). It returns fewer than `n` times if the search window (below) has fewer; `n=0`
  returns `[]`.
- `cronsched.prev_time(expression, start)` returns the latest matching time strictly before `start` as such a
  string, or `None` if the search window has none.
- `cronsched.matches(expression, moment)` returns `True` if `moment` (microseconds ignored) matches.
- `start` and `moment` are either a naive `datetime.datetime` (which may have microseconds) or a string
  `YYYY-MM-DDTHH:MM` or `YYYY-MM-DDTHH:MM:SS`. Matching times are always whole seconds: with start
  `2024-01-01T10:00:00.5` and a schedule matching every second, the next time is `2024-01-01T10:00:01` and the
  previous one `2024-01-01T10:00:00`.
- `expression` arguments are strings; every function raises `CronError` for an invalid expression.

Search window: `next_times` considers only times `t` with `start < t <= start + 146097 days` and
`t <= 9999-12-31T23:59:59`; `prev_time` only times with `start - 146097 days <= t < start` and
`t >= 0001-01-01T00:00:00`. (146097 days are 400 Gregorian years, after which every schedule repeats, so a
schedule without a match in the window never matches at all.)

Speed: one call must finish in well under a second even when the next match is decades away or there is none at
all. Walking through the window minute by minute is far too slow; skip whole days and months. All calls of a
case together get 3 seconds (cases with a far-away or missing match have a single call).

## Command line

`python -m cronsched next EXPRESSION --from START [-n N]` prints the next times, one per line (`-n` defaults to
1). `python -m cronsched prev EXPRESSION --from START` prints the previous time or the line `none`.
`python -m cronsched check EXPRESSION` prints `ok`. Exit code 0. For an invalid expression every command prints
nothing on stdout, prints `error: <CronError message>` as one line on stderr and exits with code 2.

## Expressions

An expression has 5 fields `minute hour day-of-month month day-of-week` or 6 fields
`second minute hour day-of-month month day-of-week`, separated by one or more spaces or tabs; leading and
trailing spaces and tabs are ignored. With 5 fields the second is 0.

| Field | Values | Names | `*` means |
| --- | --- | --- | --- |
| second | 0-59 | | 0-59 |
| minute | 0-59 | | 0-59 |
| hour | 0-23 | | 0-23 |
| day-of-month | 1-31 | | 1-31 |
| month | 1-12 | `JAN`-`DEC` | 1-12 |
| day-of-week | 0-7 (0 and 7 are Sunday) | `SUN`, `MON`, `TUE`, `WED`, `THU`, `FRI`, `SAT` (0-6) | 0-6 |

A field is a comma-separated list of items; a time matches a field if it matches any item. Letters are
case-insensitive everywhere (`jan`, `Mon`, `l`, `lw`). Names are exactly the three-letter forms and may be used
wherever a number of their field may be used, also in ranges (`MON-FRI`, `2-MAR`). Items:

- `N`: the value N (decimal digits, leading zeros allowed).
- `N-M`: the values N to M inclusive. N must not be greater than M (`SAT-SUN` is invalid; write `6-7` or
  `SAT,SUN`).
- `*`: all values of the "`*` means" column.
- `*/S`, `N-M/S`, `N/S`: every S-th value of `*`, of `N-M`, or of `N-E` where E is the end of the "`*` means"
  range (59, 59, 23, 31, 12, 6). Examples: minute `50/4` = 50, 54, 58; day-of-week `1/2` = Monday, Wednesday,
  Friday; day-of-week `*/3` = Sunday, Wednesday, Saturday; day-of-week `7/2` means `7-6/2` and is invalid.
- `?`: allowed only as the whole day-of-month or day-of-week field; it means the same as `*` there.
- day-of-month only:
  - `L`: the last day of the month; `L-N` (N = 0..30): N days before the last day; it does not match in a month
    where that day would be before the 1st.
  - `LW`: the last weekday (Monday to Friday) of the month.
  - `NW` (N = 1..31): the weekday nearest to day N of the same month, never crossing into another month: if day N
    is a Saturday, the Friday before (but the Monday after, the 3rd, when N is 1); if it is a Sunday, the Monday
    after (but the Friday before when N is the last day of the month); otherwise day N itself. In a month without
    day N it does not match.
- day-of-week only:
  - `DL` (D = day number 0-7 or name): the last such weekday of the month, e.g. `5L` or `FRIL` = last Friday.
  - `D#k` (k = 1..5): the k-th such weekday of the month, e.g. `FRI#3`; `MON#5` does not match in months with only
    four Mondays.
- These special items may appear in lists with other items, e.g. `1W,15W,L` or `MON#1,FRI#3`; they cannot take a
  step and cannot be part of a range.

A time matches when its second, minute, hour and month match their fields and its day matches the day rule.
Day rule (Vixie cron): a day field is *unrestricted* if its text starts with `*` or is `?`. If both the
day-of-month field and the day-of-week field are restricted, a day matches if it matches **either** field;
otherwise it must match **both** (an unrestricted field still applies its values, e.g. `*/2`).
Examples: `0 0 13 * FRI` runs on every 13th and on every Friday; `0 0 */2 * MON` runs on Mondays that fall on an
odd day of the month; `0 0 *,15 * MON` runs on every Monday.

Macros (the whole expression, case-insensitive, surrounding spaces and tabs allowed): `@yearly` and `@annually`
= `0 0 1 1 *`, `@monthly` = `0 0 1 * *`, `@weekly` = `0 0 * * 0`, `@daily` and `@midnight` = `0 0 * * *`,
`@hourly` = `0 * * * *`.

## Errors

`CronError` is a subclass of `ValueError`; `str(error)` is exactly `<field>: <code>: <item>`. The expression is
checked in this order, and the first problem found is reported:

1. If the expression (after removing leading and trailing spaces and tabs) starts with `@`, it must be one of the
   macros; otherwise `expression: unknown-macro: <the stripped expression>`, e.g.
   `expression: unknown-macro: @daily 5`.
2. The number of fields must be 5 or 6; otherwise `expression: field-count: <number of fields>` (0 for an empty
   or blank expression).
3. Fields are checked from left to right; within a field the comma-separated items from left to right (an empty
   item counts as an item with the text ``). `<field>` is `second`, `minute`, `hour`, `day-of-month`, `month` or
   `day-of-week`; `<item>` is the item exactly as written (original case). For each item, in this order:
   - `syntax`: the item does not have one of the forms above for its field. This includes empty items
     (`1,,2`), unknown or longer names (`MONDAY`, `JAN` in day-of-month), a missing number (`5-`, `*/`, `MON#`),
     `?` anywhere except as the whole day field, `L`/`W`/`#` forms in the wrong field or with a step or range
     (`L/2`, `1-5W`), and `L` alone in day-of-week.
   - `out-of-range`: a number or name value outside the field's values (`60`, `0` in day-of-month, `8` in
     day-of-week), N outside 0..30 in `L-N`, N outside 1..31 in `NW`, k outside 1..5 in `D#k`.
   - `reversed-range`: the start of a range is greater than its end (`5-1`, `FRI-MON`, day-of-week `7/2`).
   - `bad-step`: the step is 0 or greater than the number of values of the field (60, 60, 24, 31, 12, 7 for
     second, minute, hour, day-of-month, month, day-of-week). `*/60` is valid for minutes.

Examples: `61 * * * *` → `minute: out-of-range: 61`; `70-1 * * * *` → `minute: out-of-range: 70-1`;
`10-5/0 * * * *` → `minute: reversed-range: 10-5/0`; `* * * * MON#6` → `day-of-week: out-of-range: MON#6`;
`1,,2 * * * *` → `minute: syntax: ` (empty item, the message ends with a space);
`0 0 1 1 MON 2024` → `month: syntax: MON` (six fields, so `MON` is in the month field).
