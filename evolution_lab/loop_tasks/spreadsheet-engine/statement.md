# Spreadsheet engine

Build the Python package `sheet` in this repository: a spreadsheet engine with formulas, incremental
recalculation, cycle detection, copying of formulas and insertion/deletion of rows and columns. Use the
Python 3.13 standard library only. The starter code in `sheet/` is an incomplete draft; `sheet/refs.py` is
complete. You may restructure everything except the public API below.

The hidden evaluation imports `sheet` from the repository root in a fresh Python process, replays sequences
of edits on one `Sheet` and compares values, displayed text, input texts and CSV output after many of the
steps. It uses only the API below and only inputs this statement defines.

## Public API

`from sheet import Sheet, CellError`

| Call | Meaning |
|---|---|
| `Sheet()` | an empty sheet |
| `set(addr, text)` | set the input text of a cell; `''` clears the cell |
| `get_input(addr) -> str` | the cell's input text (`''` if empty); formulas as rewritten by copy and structural changes |
| `value(addr)` | the cell's value: `float`, `str`, `bool`, a `CellError`, or `None` for an empty cell |
| `display(addr) -> str` | the cell's displayed text (see Display) |
| `copy(source, target)` | copy the input of `source` into `target` (see Copy) |
| `insert_rows(row, count=1)`, `delete_rows(row, count=1)` | structural changes (see Structural changes) |
| `insert_cols(col, count=1)`, `delete_cols(col, count=1)` | `col` is a column name such as `'C'` |
| `to_csv() -> str` | the displayed sheet as CSV (see CSV) |

`CellError` is a class with an attribute `code` holding one of `#DIV/0!`, `#VALUE!`, `#REF!`, `#NAME?`,
`#CYCLE!`; `str()` of it is the code. Error values are returned, never raised.

Every value returned by `value()` and `display()` must already reflect all previous edits.

### Addresses and arguments

An address is one or two ASCII letters followed by a row number without leading zeros, e.g. `B3`, `zz10000`.
Letters are case-insensitive. Columns run from `A` to `ZZ` (`A`..`Z`, then `AA`, `AB`, .., `AZ`, `BA`, ..,
`ZZ`; 702 columns), rows from 1 to 10000. Anything else (including `$`, spaces, `A0`, `AAA1`, `B10001`) makes
the call raise `ValueError`. `set` raises `TypeError` if `text` is not a `str`. Structural methods raise
`ValueError` if `row` is not an `int` in 1..10000, if `col` is not one or two ASCII letters, or if `count` is
not an `int` >= 1. A call that raises changes nothing.

## Cell inputs

* `''` - the cell becomes empty.
* Text starting with `=` - a formula (the rest of the text is the formula expression).
* Text that matches `[+-]?(D+(\.D*)?|\.D+)([eE][+-]?D+)?` in full, where `D` is an ASCII digit `0-9`, is a
  number: its value is Python `float(text)`. Nothing is stripped: `' 5'` and `'5 '` are text. Inputs whose
  value is not finite are never tested.
* Anything else is text, including `TRUE` and `FALSE`.

## Values and display

Values are numbers (Python `float`), text (`str`), booleans (`bool`) and errors (`CellError`). An empty
cell has the value `None`. A formula never evaluates to "empty": a formula whose result would be an empty
cell (e.g. `=B1` with `B1` empty) has the value `0.0`.

`display()` text and the text form used by `&`, `CONCAT` and `LEN`:

* number `x`: if `x` is integral and `abs(x) < 1e15`, the integer without decimal point (`3.0` -> `3`,
  `-0.0` -> `0`); otherwise Python `format(x, '.15g')` (`1/3` -> `0.333333333333333`, `1e15` -> `1e+15`)
* text: itself; booleans: `TRUE` / `FALSE`; errors: the code; empty cell: `''`

## Formulas

### Lexical rules

Spaces and tabs may appear between tokens. Tokens:

* Number literal: ASCII digits, optionally `.` followed by at least one digit, optionally an exponent
  `e`/`E`, optional sign, at least one digit. `.5`, `1.`, `1e` are syntax errors.
* String literal: `"..."`; `""` inside stands for one `"`.
* Boolean: `TRUE` / `FALSE` in any letter case, unless the next token is `(` (then it is a function name).
* Reference: optional `$`, one or two ASCII letters, optional `$`, a row number without leading zero, inside
  the sheet (columns up to `ZZ`, rows up to 10000), and not directly followed by an ASCII letter, digit, `_`,
  `(`, `$` or `.`. `$` makes that part absolute (it matters only for copy). Case-insensitive.
* Range: reference `:` reference with no spaces around `:`. It covers the rectangle spanned by the two
  corners, in any corner order (`B5:A1` = `A1:B5`). A `:` after a reference not followed by a reference is a
  syntax error.
* `#REF!`: an error literal (written by structural changes and copy, may also be typed).
* Name: an ASCII letter followed by ASCII letters, digits, `_` and `.` (when it is not a reference or a
  boolean). A name followed by `(` is a function call (function names are case-insensitive); any other name
  evaluates to `#NAME?`. Out-of-sheet references such as `A10001` or `ZZZ1` are names; with a leading `$`
  they are syntax errors.
* Operators: `+ - * / ^ & = <> < <= > >= ( ) ,`

Any other character, or a token sequence that does not match the grammar, is a syntax error. A formula
with a syntax error (including the empty formula `=`) has the value `#NAME?` and has no references.

### Grammar and precedence (lowest first)

1. comparisons `= <> < <= > >=` (left-associative: `1<2<3` is `(1<2)<3`)
2. `&` (left-associative)
3. `+ -` (left-associative)
4. `* /` (left-associative)
5. `^` (right-associative: `2^3^2` = 512)
6. unary `+ -` (bind tighter than `^`: `-2^2` = 4, `2^-1` = 0.5, `2^-1^2` = 2)
7. literals, references, ranges, `#REF!`, names, calls `NAME(arg, ...)` (zero or more comma-separated
   arguments), parentheses

### Evaluation

Evaluation is pure: a formula's value depends only on the current values of the cells it references.
Values of referenced cells: number, text, boolean, error, or *empty* for an empty cell.

* **Error propagation.** Unless stated otherwise, both operands of an operator are evaluated and if either
  is an error the result is the left operand's error if it has one, else the right operand's.
* **Numbers from values** (arithmetic `+ - * / ^`, unary `+ -`, `ROUND`): number as is, `TRUE`=1, `FALSE`=0,
  empty=0, text -> `#VALUE!` (no text-to-number conversion, `="3"+1` is `#VALUE!`).
* **Arithmetic.** IEEE double arithmetic (Python `float`). `x/0` -> `#DIV/0!`. `x^y`: `0^y` with `y<0` ->
  `#DIV/0!`; `x<0` with non-integral `y` -> `#VALUE!`; `0^0` = 1. Any arithmetic result (including SUM and
  AVERAGE totals and ROUND) that overflows or is not finite -> `#VALUE!`.
* **`&`** concatenates the text forms (see Display) of both operands.
* **Comparisons** give a boolean. If one side is empty it is replaced by the other side's kind of zero value
  (`0`, `""` or `FALSE`); two empties compare equal. Values of different kinds order as numbers < texts <
  booleans. Numbers compare numerically, booleans `FALSE < TRUE`, texts compare after Python `str.lower()`
  by code point (`"a" = "A"`, `"Z" < "a"` is false).
* **Booleans as conditions** (`IF`, `NOT`): boolean as is, number -> `x != 0`, empty -> `FALSE`,
  text -> `#VALUE!`.
* A range used anywhere other than as a direct argument of `SUM AVERAGE MIN MAX COUNT AND OR CONCAT` is
  `#VALUE!` (e.g. `=A1:A2`, `=A1:A2+1`, `=IF(A1:A2,1,2)`, `=LEN(A1:B1)`).
* A reference to an empty cell is *empty*; a formula whose result is empty has value 0 (see above).

### Functions

Unknown function -> `#NAME?`. Wrong number of arguments -> `#VALUE!`. Both are decided before any argument
is evaluated.

For `SUM AVERAGE MIN MAX COUNT AND OR CONCAT`, an argument that is *exactly* a range or a single reference
(not parenthesised, no operator) is a **reference argument**: it contributes the values of its cells, range
cells in row-major order (top row first, left to right). Any other argument is a **scalar argument**: it
contributes its single value. Arguments are processed left to right; the first error met (in this order) is
the result, except for `COUNT`.

| Function | Result |
|---|---|
| `SUM(a, ...)` | sum of the numbers. Reference arguments: numbers count; text, booleans, empty are skipped. Scalar arguments: numbers count, booleans count as 1/0, empty is skipped, text -> `#VALUE!`. Added left to right starting from 0.0. |
| `AVERAGE(a, ...)` | the SUM of the same numbers divided by their count; no numbers -> `#DIV/0!` |
| `MIN(a, ...)`, `MAX(a, ...)` | smallest / largest of the same numbers; no numbers -> 0 |
| `COUNT(a, ...)` | number of values that are numbers (from both kinds of arguments); errors are not counted and not propagated |
| `AND(a, ...)`, `OR(a, ...)` | booleans as is, numbers as `x != 0`; reference arguments skip text and empty; scalar arguments: text -> `#VALUE!`, empty skipped. No values at all -> `#VALUE!`. |
| `CONCAT(a, ...)` | concatenation of the text forms of all values (empty cells contribute `''`) |
| `IF(c, a)`, `IF(c, a, b)` | `c` as condition; error -> that error. Evaluates **only** the chosen branch. False without `b` -> `FALSE`. |
| `NOT(x)` | negation of `x` as condition |
| `ROUND(x, d)` | `x`, `d` converted to numbers (`x` first for errors); `d` truncated toward zero to an integer; rounds `x` to `d` decimal places (negative `d`: to tens, hundreds, ..) with ties away from zero, applied to the shortest decimal representation of `x` (Python `repr`), so `ROUND(2.675, 2)` = 2.68, `ROUND(-2.5, 0)` = -3 |
| `LEN(x)` | length of the text form of `x` (number of Python characters) |

Tested `ROUND` digit counts are within -20..20.

### Cycles

The references of a formula are all references and all cells of all ranges written in it, including those
in `IF` branches that are not taken and in arguments of unknown functions. A formula cell is **in a cycle**
if following references from it (through formula cells) leads back to it. Every cell in a cycle has the
value `#CYCLE!`. Other cells that reference cycle cells evaluate normally with that value (so
`=COUNT(A1)` gives 0 and `=IF(TRUE,1,A1)` gives 1 even if `A1` is in a cycle). Breaking a cycle by an edit
restores normal values.

## Copy

`copy(source, target)` sets the input of `target` to that of `source` (an empty source clears the target).
Formulas are adjusted: every reference part without `$` moves by the offset from source to target (row
offset for rows, column offset for columns); parts with `$` stay. A reference that would leave the sheet
becomes `#REF!`; a range becomes `#REF!` if either corner would leave the sheet. If the source formula has a
syntax error its text is copied unchanged. Non-formula inputs are copied as is.

## Structural changes

`insert_rows(row, count)` inserts `count` empty rows before row `row`: every cell at row >= `row` moves down
by `count`. `delete_rows(row, count)` removes rows `row`..`row+count-1` (rows past 10000 do not exist) and
moves the cells below up. Columns work the same way with column numbers.

`insert_*` raises `ValueError` (and changes nothing) if a non-empty cell would move past the last row
(column).

In every formula of the sheet, references are rewritten so that they keep pointing to the same cells:

* Single reference into a deleted row/column, or moved past the end of the sheet -> `#REF!`.
* Range (rows, analogous for columns): with corners at rows `a` and `b`, if no row of `min(a,b)..max(a,b)`
  survives a deletion the range becomes `#REF!`; otherwise the top corner row becomes the new row of the
  first surviving row, the bottom corner row becomes the new row of the last surviving row. Insertion simply
  moves each corner that is at or below the insertion row; a range with a corner moved past the end of the
  sheet becomes `#REF!`. Corner order is kept as written (`A5:A1` stays bottom-first).
* `$` does not prevent the rewrite (it only matters for copy).

Only reference and range tokens are re-emitted, in canonical form: optional `$`, column letters in upper
case, optional `$`, row number (`a$3` -> `A$3`). This happens to every reference in every formula on every
structural change, even when it does not move. All other characters (spaces, function name spelling, string
literals, `#REF!` already present) are kept exactly. Formulas with syntax errors are left unchanged.

Copy uses the same canonical re-emission.

## CSV

`to_csv()` returns `''` for a sheet without non-empty cells. Otherwise the rectangle from `A1` to the
largest row and the largest column holding a non-empty cell, one line per row, fields separated by `,`,
every line ending with `\n`. Each field is the displayed text of the cell; a field containing `,`, `"`, `\r`
or `\n` is enclosed in `"` with `"` doubled.

## Scale and speed

Sheets in tests have up to about 12,000 non-empty cells; dependency chains are up to 10,000 cells long and
must work under Python's default recursion limit, so evaluation and cycle detection must not recurse along
dependency chains. Ranges cover at most 10,000 cells.

Some tests are timed. A timed test is a whole edit sequence (thousands of `set` calls with value reads in
between, or a few structural changes on a sheet with about 1,000 formulas). Its CPU time (including
interpreter start and import) must stay within 40 times the CPU time that CPython needs for this snippet on
the same machine:

```python
def work(n):
    table = {}
    total = 0
    for i in range(n):
        total = (total + i * i) % 1000003
        table[i & 1023] = total
    return total
work(1000000)
```

A design that recomputes every formula after every edit is far too slow. Recompute only the cells that
depend (directly or indirectly) on a change, or compute values lazily.

## Not tested

Values of inputs or literals that are not finite; `ROUND` digits outside -20..20; formulas nested deeper than
about 30 levels; non-ASCII text in comparisons; anything not described here.
