# Pebble interpreter

Pebble is a small dynamically typed language. The repository contains the start of its interpreter in the
package `pebble`: a complete lexer, a parser that handles only part of the grammar, and no evaluator. Finish the
interpreter so that `python -m pebble PROGRAM` runs a Pebble program exactly as specified here.

## Running programs

`python -m pebble PROGRAM` reads the UTF-8 file `PROGRAM`, parses all of it, then runs it.

* Output of `print` goes to standard output. A program that finishes normally exits with status `0` and writes
  nothing to standard error.
* A syntax error (anything the grammar below does not accept, and the static rules listed with it) is reported
  before anything runs: nothing is printed to standard output, standard error gets exactly one line
  `line N: SyntaxError: <message>`, and the exit status is `1`. N is the line of the first token at which the
  program cannot be parsed (for an unterminated string or a bad escape: the line where the problem is; at the
  end of the input: the line of the last token). The text after `SyntaxError: ` is up to you.
* A runtime error stops the program. Everything printed so far stays on standard output; standard error gets
  exactly one line `line N: Kind: message` (exact format and messages below) and the exit status is `1`.
* Lines are counted from 1; only `\n` ends a line.

### Speed

Every hidden program has a wall-clock limit of 10 seconds. Some programs are performance tests with a few
million basic operations each (for example a `while` loop with 10^6 iterations doing arithmetic and
assignments, two nested `for` loops of 1000 iterations each, a sieve over 400 000 list elements, 400 000 calls of
a small function, 300 000 map updates, 500 000 closure calls). A performance test passes only if the whole
`python -m pebble` process (startup included) uses at most **20 times the CPU time** that CPython 3.13 needs to
run this calibration script on the same machine (measured right before, best of three):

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

On a machine where the script takes 0.1 s of CPU time, the budget is 2 s; the reference implementation needs
about 1 s for each of these programs. A straightforward tree-walking evaluator (a visitor that dispatches on
node types, recursive environment lookups, exceptions for control flow) needs 2.5 to 5 times as much and fails.
Measure your interpreter against this budget.

## Lexical structure

* Whitespace (space, tab, `\r`, `\n`) separates tokens. `#` starts a comment that runs to the end of the line.
* Integer literals: one or more ASCII digits (`0`, `42`, `007`). There are no negative literals: `-5` is unary
  minus applied to `5`.
* String literals: `"..."` on one line. Escapes: `\n`, `\t`, `\\`, `\"`; any other backslash sequence is a
  syntax error.
* Identifiers: ASCII letters, digits and `_`, not starting with a digit. Keywords: `let fn return if elif else
  while for in break continue true false nil and or not`.
* Operators and punctuation: `+ - * / % == != < <= > >= = ( ) [ ] { } , : ; .` Any other character is a syntax
  error.

## Grammar

```
program    := statement*
statement  := "let" IDENT "=" expr ";"
            | "fn" IDENT "(" params ")" block
            | "if" expr block ("elif" expr block)* ("else" block)?
            | "while" expr block
            | "for" IDENT "in" expr block
            | "return" expr? ";"
            | "break" ";" | "continue" ";"
            | block
            | target "=" expr ";"                  target := IDENT | postfix "[" expr "]"
            | expr ";"
block      := "{" statement* "}"
params     := (IDENT ("," IDENT)*)?
expr       := and_expr ("or" and_expr)*
and_expr   := not_expr ("and" not_expr)*
not_expr   := "not" not_expr | comparison
comparison := additive (("==" | "!=" | "<" | "<=" | ">" | ">=") additive)?
additive   := term (("+" | "-") term)*
term       := unary (("*" | "/" | "%") unary)*
unary      := "-" unary | postfix
postfix    := primary ( "(" args ")" | "[" expr "]" | "[" expr? ":" expr? "]" | "." IDENT "(" args ")" )*
args       := (expr ("," expr)*)?
primary    := INT | STRING | "true" | "false" | "nil" | IDENT | "(" expr ")"
            | "[" (expr ("," expr)* ","?)? "]"
            | "{" (expr ":" expr ("," expr ":" expr)* ","?)? "}"
            | "fn" "(" params ")" block
```

* A statement that starts with `{` is a block (never a map literal); a statement that starts with `fn` followed
  by an identifier is a function declaration.
* Comparisons do not chain: `a < b < c` and `a == b != c` are syntax errors (write `(a < b) == c`).
* Binary operators of one level associate to the left: `10 - 4 - 3` is `3`, `20 / 4 / 2` is `2`.
* `x.name` is only allowed as a method call `x.name(...)`.
* Static rules (syntax errors): `break`/`continue` outside a loop body (a function body starts outside any
  loop, even when the function is written inside a loop); `return` outside a function; the same parameter name
  twice in one parameter list (reported at the second one); an assignment whose left side is not a name or an
  index expression.

## Values

`int` (arbitrary precision, no size limit), `string` (immutable sequence of characters), `bool` (`true`,
`false`), `nil`, `list` (mutable sequence), `map` (mutable mapping from int or string keys to values, ordered by
first insertion), `function` (user functions and builtins). Lists, maps and functions are references:
assigning or passing them never copies.

The **type names** used in messages are `int`, `string`, `bool`, `nil`, `list`, `map`, `function`.

### Converting values to text

`print` and `str()` use this text form:

* int: decimal digits with a leading `-` if negative, all digits however long the number is.
* string: the characters themselves at the top level; inside a list or map it is quoted: `"` + text with `\`
  written as `\\`, `"` as `\"`, newline as `\n`, tab as `\t` + `"`.
* `true`, `false`, `nil`.
* list: `[` + element forms joined by `, ` + `]`, e.g. `[1, "a", [nil]]`.
* map: `{` + `key: value` pairs in key order joined by `, ` + `}`, e.g. `{"b": 1, 2: [3]}`, empty `{}`.
* functions: `<fn NAME>` for a function declared with `fn NAME(...)`, `<fn>` for a function expression
  `fn(...) {...}`, `<builtin NAME>` for a builtin.

## Environments and scoping

* An **environment** maps names to values and has a parent environment. The program runs in the global
  environment, whose parent holds the builtins (`print`, `len`, `str`, `int`, `type`, `range`); builtins can be
  shadowed like any other name.
* `let x = e;` evaluates `e`, then adds `x` to the current environment. If the current environment already
  contains `x`: `NameError: x is already declared` (an outer `x` is fine: the new one shadows it).
* `fn f(a, b) { ... }` adds `f` to the current environment (same rule), bound to a function whose name is `f`.
* Every block `{ ... }` (including the blocks of `if`/`elif`/`else` and `while`) runs in a new environment
  whose parent is the current one; declarations inside it disappear at its end.
* A function value remembers the environment in which it was created. Calling it creates a new environment
  whose parent is that remembered environment, binds the parameters there and runs the body's statements
  **directly in that environment** (so `fn f(x) { let x = 1; }` raises `NameError: x is already declared`).
* A name is looked up at the moment it is evaluated, starting in the current environment and moving outward;
  `NameError: undefined variable x` if it is nowhere. So functions can use names declared after them
  (mutual recursion works), and a closure sees later assignments to captured variables. Example:

```
let a = "global";
{
    fn show() { print(a); }
    show();              # global
    let a = "block";
    show();              # block
}
```

* `x = e;` evaluates `e`, then assigns to the nearest environment (from the current one outward) that contains
  `x`; `NameError: undefined variable x` if there is none.
* `for x in e { ... }` runs every iteration in a **new** environment containing only `x`, and the body block in
  a new environment inside it. Closures created in different iterations therefore see different `x`.

## Statements

* `if`/`elif`: the conditions are evaluated in order; the first `true` one selects its block, otherwise `else`
  (if present). `while c { ... }` repeats while `c` is `true`. A condition must be a bool:
  `TypeError: condition must be bool, got T`, reported at the line of its `if`, `elif` or `while` keyword.
* `for x in e`: `e` must be a list (iterates over its elements), a string (its characters as one-character
  strings) or a map (its keys in order); otherwise `TypeError: cannot iterate over T` at the line of `for`.
  The loop iterates over a snapshot taken when the loop starts: changing the list or map inside the loop does
  not change which items are visited.
* `break` leaves the innermost loop, `continue` starts its next iteration.
* `return e;` leaves the current function with the value of `e`, `return;` with `nil`. A function that ends
  without `return` returns `nil`.
* `a[i] = e;` evaluates `a`, then `i`, then `e`, then stores (rules under Indexing).
* An expression statement evaluates the expression and discards the value.

## Expressions

Operands, arguments, list elements and map entries (key, then value) are evaluated left to right; the callee
of a call before its arguments; the receiver of a method call before its arguments.

### Operators

| Expression | Allowed operand types | Result | Otherwise (TypeError message) |
| --- | --- | --- | --- |
| `a + b` | int+int, string+string, list+list | sum, concatenation (new list) | `cannot add T1 and T2` |
| `a - b` | int-int | difference | `cannot subtract T1 and T2` |
| `a * b` | int*int; string*int, int*string, list*int, int*list | product; repetition (count <= 0 gives empty) | `cannot multiply T1 and T2` |
| `a / b` | int/int | quotient rounded toward negative infinity (`-7 / 2` is `-4`) | `cannot divide T1 and T2` |
| `a % b` | int%int | `a - b * (a / b)`: sign of the divisor (`-7 % 3` is `2`, `7 % -3` is `-2`) | `cannot modulo T1 and T2` |
| `-a` | int | negation | `cannot negate T` |
| `a < b`, `<=`, `>`, `>=` | int with int, string with string (by Unicode code points, `"B" < "a"`, `"ab" < "abc"`) | bool | `cannot compare T1 and T2` |
| `a == b`, `a != b` | any | bool | — |
| `not a` | bool | bool | `operand of not must be bool, got T` |
| `a and b`, `a or b` | bool | bool | `operands of and must be bool, got T` (`or` likewise) |

* Division or modulo by zero (after the type check): `ZeroDivisionError: division by zero` /
  `ZeroDivisionError: modulo by zero`.
* `and`/`or` short-circuit: `a and b` evaluates `a`; if it is `false` the result is `false` and `b` is not
  evaluated; otherwise the result is `b`. `a or b` likewise with `true`. Each evaluated operand must be a bool.
* Equality: values of different types are never equal (`1 == true` is `false`, `nil == false` is `false`).
  Lists are equal if they have the same length and equal elements in order; maps if they have the same keys
  with equal values (order does not matter); functions only if they are the same function object.
* T, T1, T2 are type names of the operand values.

### Indexing and slicing

* `s[i]` on a list or string: `i` must be an int (`TypeError: list indices must be int, got T`, or `string
  indices ...`). Negative `i` counts from the end (`-1` is the last element). Out of range:
  `IndexError: list index out of range` / `IndexError: string index out of range`. A string index gives a
  one-character string.
* `m[k]` on a map: `k` must be an int or a string (`TypeError: invalid map key type: T`); a missing key gives
  `KeyError: K` where K is the key's quoted form (`KeyError: "abc"`, `KeyError: 5`).
* Indexing any other value: `TypeError: T is not indexable`.
* `a[i] = v`: for a list `i` must be an int in range (same messages as reading); for a map the key rules
  above apply and the key is inserted or updated; for a string `TypeError: string does not support item
  assignment`; for other values `TypeError: T does not support item assignment`.
* `s[a:b]` on a list or string returns a new list/string. Missing `a` means 0, missing `b` means the length;
  negative bounds count from the end (add the length); after that both are clamped to `0..length`; if `a >= b`
  the result is empty. So `"pebble"[1:3]` is `"eb"`, `[1, 2, 3][-2:]` is `[2, 3]`, `"abc"[2:100]` is `"c"`.
  Bounds must be ints (`TypeError: slice bounds must be int, got T`); other values: `TypeError: T is not
  sliceable`.

### Literals

* `[a, b]` creates a new list. `{k: v, ...}` creates a new map; keys must be ints or strings
  (`TypeError: invalid map key type: T`, reported at the line of that entry's `:`). A repeated key keeps its
  first position and gets the later value (`{1: 2, 1: 3}` is `{1: 3}`). Map keys `1` and `"1"` are different.
* `fn(params) { ... }` creates a function (see scoping).

### Calls

* Calling a user function with the wrong number of arguments: `TypeError: wrong number of arguments: expected
  N, got M`. Calling a value that is not a function: `TypeError: T is not callable`.
* **Recursion limit**: at most 1000 user-function calls may be active at the same time. The call that would
  become the 1001st active one fails with `RecursionError: maximum recursion depth exceeded` (so a function that
  recurses to depth 1000 works). Builtin and method calls do not count.

### Builtins

| Call | Result |
| --- | --- |
| `print(v1, ..., vn)` | writes the text forms separated by single spaces, then `\n`; `print()` writes an empty line. Returns `nil`. |
| `len(x)` | number of characters, elements or keys; other types: `TypeError: len() argument must be string, list or map, got T` |
| `str(x)` | the text form of x |
| `int(x)` | an int stays the same; a string of an optional `-` followed by one or more ASCII digits gives that number (`int("007")` is `7`); any other string: `ValueError: invalid integer: S` with S the quoted string; other types: `TypeError: int() argument must be string or int, got T` |
| `type(x)` | the type name as a string |
| `range(stop)`, `range(start, stop)`, `range(start, stop, step)` | a new list `start, start+step, ...` up to but excluding `stop` (start 0, step 1 by default; a negative step counts down); arguments must be ints (`TypeError: range() arguments must be int, got T`); step 0: `ValueError: range() step must not be zero` |

Wrong argument counts for builtins: `TypeError: wrong number of arguments: expected N, got M` where N is `1`
for `len`, `str`, `int`, `type` and `1 to 3` for `range` (`print` takes any number).

### Methods

`x.name(args)`. An unknown method: `AttributeError: T has no method name`. A wrong number of arguments:
`TypeError: wrong number of arguments: expected N, got M`. An argument that must be a string or int but is not:
`TypeError: name() argument must be string, got T` (or `int`).

| List method | Effect |
| --- | --- |
| `push(x)` | appends x; returns `nil` |
| `pop()` | removes and returns the last element; empty list: `IndexError: pop from empty list` |
| `insert(i, x)` | inserts x before index i (int); negative i counts from the end; i is clamped to `0..length` (`insert(100, x)` appends); returns `nil` |
| `contains(x)` | `true` if some element equals x |
| `index_of(x)` | index of the first element equal to x, or `-1` |
| `join(sep)` | the elements (all must be strings, else `TypeError: join() requires a list of strings`) joined with the string sep |
| `sort()` | sorts in place ascending; all elements must be ints or all strings (an empty list is fine), else `TypeError: sort() requires all ints or all strings`; returns `nil` |
| `reverse()` | reverses in place; returns `nil` |
| `copy()` | a new list with the same elements |

| String method | Result |
| --- | --- |
| `upper()`, `lower()` | ASCII letters converted, other characters unchanged |
| `trim()` | without leading and trailing spaces, tabs, `\r` and `\n` |
| `split(sep)` | list of the pieces between occurrences of sep (non-empty, else `ValueError: split() separator must not be empty`): `"a,b,,c".split(",")` is `["a", "b", "", "c"]`, `"".split(",")` is `[""]` |
| `find(sub)` | index of the first occurrence of sub, or `-1` (`find("")` is `0`) |
| `replace(old, new)` | every non-overlapping occurrence of old (scanned left to right) replaced by new; old must be non-empty, else `ValueError: replace() pattern must not be empty` |
| `starts_with(s)`, `ends_with(s)`, `contains(s)` | bool |

| Map method | Result |
| --- | --- |
| `keys()`, `values()` | new list of the keys / values in order |
| `has(k)` | bool |
| `get(k, default)` | the value for k, or default if k is missing |
| `remove(k)` | removes k and returns its value; missing: `KeyError: K`. Inserting a removed key again puts it at the end. |

For `has`, `get` and `remove` the key must be an int or string (`TypeError: invalid map key type: T`).

## Which line an error reports

| Error | Line |
| --- | --- |
| operator errors (`+ - * / % < <= > >= not and or`, unary `-`) | the line of the operator token |
| call errors (not callable, argument count, errors raised inside a builtin, recursion limit) | the line of the call's `(` |
| method call errors (unknown method, argument count, errors raised by the method) | the line of the method name |
| indexing, slicing, index assignment | the line of the `[` |
| `NameError` for reading or assigning `x`, or declaring it twice | the line of that identifier `x` |
| conditions, `for` iteration | the line of the `if`/`elif`/`while`/`for` keyword |
| invalid map key in a map literal | the line of the entry's `:` |

An error inside a function reports the line inside the function where it happens, not the line of the call.

Example (exit status 1):

```
print("start");
let total = 1 *
    2 -
    "three";
```

prints `start` to standard output and `line 3: TypeError: cannot subtract int and string` to standard error.

## Evaluation

The hidden tests run randomly generated programs (with equivalent Python programs as the oracle) and
hand-written programs for errors, scoping, closures, recursion, big integers and performance. Standard output,
standard error and the exit status must all match exactly (for syntax errors only the `line N: SyntaxError:`
prefix of the single standard-error line is compared). Programs in the tests use only ASCII text and never print
a list or map that contains itself.
