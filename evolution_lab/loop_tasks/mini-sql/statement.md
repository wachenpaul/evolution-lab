# Mini SQL engine

The repository contains `minisql`, the beginning of an in-memory SQL engine: a working tokenizer, a parser
that understands a few statements and a toy executor that can only scan one table. Finish it into a complete
engine for the SQL subset specified below. The behaviour follows SQLite wherever this text does not say
otherwise, but this text is the specification: where it differs from SQLite, this text wins.

The hidden evaluation runs your engine in a separate Python process in which importing `sqlite3` or `_sqlite3`
(or loading a SQLite library in any other way) and starting subprocesses fail. Use only your own code. You may
of course use `sqlite3` while developing, for example to compare results.

## Interface

```python
from minisql import Database, SQLError

db = Database()
db.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")   # -> []
db.execute("INSERT INTO t VALUES (1, 'a'), (2, NULL)")             # -> []
db.execute("SELECT id, name FROM t ORDER BY id DESC")              # -> [(2, None), (1, 'a')]
```

* `Database()` creates an empty database. Databases are independent of each other.
* `execute(sql)` runs exactly one statement (an optional trailing `;` is allowed; more than one statement is a
  syntax error). A `SELECT` returns a `list` of `tuple`s, one tuple per result row, one element per result
  column. Every other statement returns `[]`.
* Values are Python objects: NULL is `None`, INTEGER is `int`, REAL is `float`, TEXT is `str`. Booleans never
  appear: truth values are the integers `1` and `0` (or `None`). `-0.0` and `0.0` are treated as equal.
* Every error is raised as `minisql.SQLError` (a subclass of `Exception`) whose `str()` is exactly the message
  given in this text. A failing statement changes nothing.
* Command line: `python -m minisql SCRIPT` reads the file `SCRIPT` (UTF-8), splits it into statements at every
  `;` that is not inside a string literal or a `--` comment, ignores statements that contain only whitespace and
  comments, and executes them in order on one database. For every result row of a SELECT it prints one line:
  the values separated by `|`, NULL as the empty string, integers with `str()`, reals with `repr()` (`2.5`,
  `3.0`), text as is. For a statement that raises `SQLError` it prints `Error: <message>` and continues. Nothing
  else is printed to standard output. The exit status is `1` if any statement failed, otherwise `0`.

## Lexical rules

* Keywords and identifiers are case-insensitive (`select`, `SeLeCt`). Identifiers are ASCII letters, digits and
  `_`, not starting with a digit. These keywords are reserved and cannot be identifiers: `ALL AND AS ASC
  BETWEEN BY CASE CREATE CROSS DELETE DESC DISTINCT DROP ELSE END EXISTS FROM GROUP HAVING IN INNER INSERT INTO
  IS JOIN KEY LEFT LIKE LIMIT NOT NULL OFFSET ON OR ORDER OUTER PRIMARY SELECT SET TABLE THEN UNIQUE UPDATE
  VALUES WHEN WHERE`. Type names (`INTEGER`, `REAL`, `TEXT`) and function names are not reserved.
* Integer literals are digit sequences (`42`); real literals have digits on both sides of the dot (`2.5`).
  There are no negative literals: `-3` is unary minus applied to `3` (the result is still the INTEGER -3).
* String literals use single quotes; `''` inside is one quote (`'it''s'`).
* `--` starts a comment that runs to the end of the line.
* Operators: `|| * / % + - < <= > >= = == != <> ( ) , . ;`. `==` means `=`, `<>` means `!=`.
* Error messages quote names exactly as they are written in the statement being executed.

## Statements

```
CREATE TABLE name ( column-def [, column-def]* )
    column-def := column TYPE [NOT NULL | PRIMARY KEY | UNIQUE]*      TYPE := INTEGER | REAL | TEXT
DROP TABLE name
INSERT INTO name [( column [, column]* )] VALUES ( expr [, expr]* ) [, ( expr [, expr]* )]*
UPDATE name SET column = expr [, column = expr]* [WHERE expr]
DELETE FROM name [WHERE expr]
SELECT [DISTINCT | ALL] result [, result]* [FROM from] [WHERE expr] [GROUP BY expr [, expr]*] [HAVING expr]
       [ORDER BY expr [ASC | DESC] [, expr [ASC | DESC]]*] [LIMIT integer [OFFSET integer]]
    result := * | table.* | expr [[AS] alias]
    from   := item [join item [ON expr]]*            join := , | JOIN | INNER JOIN | CROSS JOIN
                                                            | LEFT JOIN | LEFT OUTER JOIN
    item   := table [[AS] alias] | ( select ) [AS] alias
```

Any other statement or any text that does not follow this grammar raises an `SQLError` whose message starts with
`syntax error` (the rest of the message is up to you). This includes unknown column types, a missing `ON`
after `LEFT JOIN`, `LIMIT` without an integer literal, and unterminated strings.

### Tables and constraints

* A table has at least one column; columns keep their declared order. Rows are kept in insertion order.
* `PRIMARY KEY` means `NOT NULL` and `UNIQUE` (this differs from SQLite, where a PRIMARY KEY column may be
  NULL or auto-numbered). At most one column per table can be the primary key.
* `UNIQUE`: no two rows have equal non-NULL values in the column (NULLs never conflict).
* Column types are strict: an INTEGER column stores only integers, a TEXT column only text, a REAL column only
  reals; an integer stored into a REAL column is converted to a real (`7` becomes `7.0`). Any other value is an
  error (no conversion).
* `INSERT` without a column list must give one value per column, in declared order. With a column list,
  values go to the listed columns and every other column gets NULL. `VALUES` expressions cannot reference
  columns (they may contain any other expression, including subqueries).
* `INSERT` processes its rows in order. For each row it checks the columns in declared order (first the
  NOT NULL rule, then the type rule), then the uniqueness of the row's PRIMARY KEY/UNIQUE columns (declared
  order) against the existing rows and the earlier rows of the same statement. The first violation is
  reported and nothing is inserted.
* `UPDATE` evaluates every assignment of a row using the row's old values (`SET a = b, b = a` swaps). It checks
  NOT NULL and type rules for the changed rows in table order, then uniqueness on the final state of the table
  (so `UPDATE t SET id = id + 1` succeeds when the new values are distinct; SQLite would check row by row).
  On any violation nothing changes.
* `UPDATE`/`DELETE` without `WHERE` affect every row; with `WHERE` only rows where the condition is true.

### Errors

| Situation | Message |
| --- | --- |
| table does not exist (any statement) | `no such table: NAME` |
| `CREATE TABLE` of an existing name | `table NAME already exists` |
| two columns with the same name | `duplicate column name: COL` (the second one) |
| two PRIMARY KEY columns | `table NAME has more than one primary key` |
| unknown column (unqualified / qualified) | `no such column: COL` / `no such column: T.COL` |
| unqualified column found in more than one table of the same FROM | `ambiguous column name: COL` |
| `INSERT` without column list, wrong count | `table NAME has K columns but N values were supplied` |
| `INSERT` with column list, wrong count | `N values for K columns` |
| `INSERT` column list names an unknown column | `table NAME has no column named COL` |
| NULL in a NOT NULL or PRIMARY KEY column | `NOT NULL constraint failed: TABLE.COL` |
| duplicate in a PRIMARY KEY or UNIQUE column | `UNIQUE constraint failed: TABLE.COL` |
| value of the wrong type | `cannot store VTYPE value in CTYPE column TABLE.COL` (e.g. `cannot store TEXT value in INTEGER column t.a`) |
| unknown function | `no such function: NAME` |
| wrong number of arguments | `wrong number of arguments to function NAME()` |
| aggregate in WHERE, ON, GROUP BY, inside another aggregate, or in INSERT/UPDATE/DELETE | `misuse of aggregate: NAME()` |
| subquery used as a value (scalar or `IN`) with more than one result column | `sub-select returns N columns - expected 1` |
| `ORDER BY k` with an integer literal `k` outside 1..N | `Mth ORDER BY term out of range - should be between 1 and N` (M is the term's position as an English ordinal: 1st, 2nd, 3rd, 4th, ..., 11th, 12th, 13th, 21st, ...) |

In the constraint messages TABLE and COL are spelled as in the `CREATE TABLE` statement; everywhere else names
are spelled as written in the failing statement. Name, function and aggregate errors are detected before
any row is read: `SELECT nope FROM empty_table` raises `no such column: nope`. In `INSERT` the checks run in this
order: table exists, column names, value counts, then the row checks.

## Expressions

Precedence, from tightest to loosest binding; binary operators of one level associate to the left:

1. unary `-`, unary `+`
2. `||`
3. `*` `/` `%`
4. `+` `-`
5. `<` `<=` `>` `>=`
6. `=` `==` `!=` `<>` `IS [NOT] NULL` `[NOT] IN` `[NOT] LIKE` `[NOT] BETWEEN ... AND ...`
7. `NOT`
8. `AND`
9. `OR`

So `NOT a = b` is `NOT (a = b)`, `1 < 2 = 1` is `(1 < 2) = 1`, and `-x || 'a'` is `(-x) || 'a'`. The bounds of
`BETWEEN` are parsed at level 5 or tighter.

### Semantics

* Arithmetic `+ - *`: NULL if either operand is NULL; INTEGER if both operands are integers, otherwise REAL.
* `/`: NULL if either operand is NULL or the divisor is zero. Two integers give the integer quotient truncated
  toward zero (`-7 / 2` is `-3`); otherwise real division (`7.0 / 2` is `3.5`).
* `%`: two integers give the remainder with the sign of the dividend (`-7 % 3` is `-1`, `7 % -3` is `1`); NULL
  if either operand is NULL or the divisor is zero.
* Comparisons yield `1`, `0` or NULL (if either side is NULL). Integers and reals compare numerically
  (`2 = 2.0` is `1`); text compares by Unicode code point (`'B' < 'a'`).
* Truth: NULL is unknown, a number is true when non-zero. `AND`, `OR`, `NOT` use three-valued logic: `NULL AND
  0` is `0`, `NULL AND 1` is NULL, `NULL OR 1` is `1`, `NULL OR 0` is NULL, `NOT NULL` is NULL. WHERE, ON,
  HAVING and `CASE WHEN` accept a row only when the condition is true (not NULL, not zero).
* `x IS NULL` / `x IS NOT NULL` yield `1` or `0`, never NULL.
* `x IN (e1, ..., en)`: `1` if x equals some ei; otherwise NULL if x is NULL or some ei is NULL; otherwise `0`.
  `x IN (SELECT ...)` works the same on the values of the subquery's single result column, except that an
  empty subquery result gives `0` even when x is NULL. `NOT IN` is `NOT (... IN ...)`: `1 NOT IN (2, NULL)` is
  NULL.
* `x BETWEEN a AND b` is `x >= a AND x <= b` (three-valued); `NOT BETWEEN` is its negation.
* `x LIKE p`: NULL if either side is NULL; `%` in p matches any sequence of characters (also empty), `_`
  exactly one character, every other character itself, with ASCII letters compared case-insensitively
  (`'Apple' LIKE 'a%'` is `1`). There is no escape character. `NOT LIKE` is the negation.
* `a || b`: NULL if either side is NULL; integers are converted to their decimal text (`'n' || 5` is `'n5'`).
* `CASE WHEN c1 THEN r1 ... [ELSE e] END`: the result of the first true condition, else `e`, else NULL.
  `CASE x WHEN v1 THEN r1 ... [ELSE e] END`: the first `vi` with `x = vi` true (so a NULL x never matches).
* Scalar functions: `COALESCE(a, b, ...)` (two or more arguments; the first non-NULL argument or NULL),
  `ABS(x)` (same type as x), `LENGTH(s)` (number of characters), `UPPER(s)`, `LOWER(s)` (ASCII letters only).
  All of them return NULL for a NULL argument (COALESCE excepted). Function names are case-insensitive.
* `(SELECT ...)` used as a value must have one result column; it yields the first result row's value or NULL
  if there are no rows. `EXISTS (SELECT ...)` yields `1` if the subquery returns at least one row, else `0`;
  `NOT EXISTS` negates it. Subqueries can reference columns of enclosing queries (correlated subqueries) and
  are evaluated for each row of the enclosing query.

### Aggregates

`COUNT(*)`, `COUNT(x)`, `SUM(x)`, `AVG(x)`, `MIN(x)`, `MAX(x)`, each optionally with `DISTINCT` before the
argument (`COUNT(DISTINCT x)`), which drops duplicate values first.

* All of them ignore NULL values. `COUNT(*)` counts rows.
* On no (non-NULL) values: `COUNT` is `0`, the others are NULL.
* `SUM` is an INTEGER if all values are integers, otherwise a REAL. `AVG` is always a REAL (`AVG` of 1 and 2 is
  `1.5`, of 2 and 2 is `2.0`). `MIN`/`MAX` return the smallest/largest value in the ordering of comparisons.
* A SELECT is an aggregate query when it has `GROUP BY`, `HAVING`, or an aggregate call in a result column or an
  `ORDER BY` term (aggregates inside a subquery belong to that subquery). Without `GROUP BY` an aggregate query
  returns exactly one row, also over zero input rows (`SELECT COUNT(*), SUM(x) FROM empty` gives `[(0, None)]`).
  With `GROUP BY`, rows with equal key values (NULLs equal each other, `1` equals `1.0`) form one group and
  there is one output row per group; HAVING filters groups. In an aggregate query, result columns, HAVING and
  ORDER BY may use aggregates, the GROUP BY expressions and columns used in GROUP BY.

## SELECT

Evaluation order: FROM (joins), WHERE, GROUP BY, HAVING, result columns, DISTINCT, ORDER BY, OFFSET, LIMIT.

* `FROM a, b` and `CROSS JOIN` pair every row of a with every row of b; `JOIN`/`INNER JOIN ... ON c` keep the
  pairs where c is true. `LEFT JOIN ... ON c` additionally keeps every left row that has no pair with c true,
  once, with NULL for all columns of the right side; c is only a join condition and never removes left rows,
  even when it only mentions left columns. Joins associate to the left.
* A table in FROM is referenced by its alias if it has one (then not by its name), otherwise by its name.
  A FROM subquery must have an alias; its columns are named by the result column aliases, or by the column
  name for a result column that is a plain column reference.
* An unqualified column name is looked up in all tables of the current SELECT's FROM; if it is not there, in
  the enclosing SELECT's FROM, and so on outward. A qualified name `t.c` is resolved the same way using the
  qualifier.
* `*` expands to all columns of all FROM items in order; `t.*` to the columns of `t`.
* `DISTINCT` removes duplicate result rows (NULLs are equal to each other).
* `ORDER BY` terms: an integer literal `k` means the k-th result column; an unqualified name equal to a result
  column alias means that result column (the alias wins over a table column of the same name); any other
  expression is evaluated on the input row (on the group, in aggregate queries). Sorting compares values like
  the comparison operators with NULL smaller than every other value: NULLs come first in `ASC` (the default)
  and last in `DESC`. Later terms break ties of earlier terms.
* `OFFSET m` skips the first m rows, `LIMIT n` keeps at most n rows.

## How the hidden tests compare results

Most hidden cases are random schemas, random data (with NULLs and duplicates) and random queries of this
subset; the expected rows come from SQLite, so follow the rules above exactly. Values are compared with their
types (`3` and `3.0` are different results). A result without ORDER BY is compared as a multiset of rows. With
ORDER BY, the rows must also come in an order consistent with the ORDER BY terms; rows whose ORDER BY values are
all equal may come in any order. Errors are compared by their exact message (only the `syntax error` prefix
for syntax errors).

The hidden tests never use the following, so their behaviour is up to you: comparisons, arithmetic,
`LIKE`, `UPPER`, `LOWER`, `LENGTH`, `BETWEEN` or `IN` that mix TEXT with numbers; TEXT used as a truth value;
REAL operands of `%` or `||`; integer results outside the 64-bit range; `LIMIT` without an `ORDER BY` that
covers every result column; a scalar subquery that returns more than one row; columns in an aggregate query
that are neither grouped nor inside an aggregate; GROUP BY by alias or position; FROM subqueries with
unaliased expression columns; duplicate table aliases in one FROM; non-ASCII text; `SUM`/`AVG` over REAL values
that are not multiples of 0.25 (so the summation order never matters); statements with more than one error.
