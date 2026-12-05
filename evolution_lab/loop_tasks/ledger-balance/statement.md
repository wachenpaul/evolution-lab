# plainledger: plain-text double-entry accounting

The repository contains `plainledger`, an unfinished tool that reads a plain-text accounting journal and prints a
balance report and a register. Finish it so that it follows the journal format and the report formats below
exactly. The hidden evaluation runs several hundred journals (hand-written edge cases and randomly generated
journals spread over several included files, with many commodities, costs, elided amounts, balance assertions,
unsorted dates, comments and filters) and compares the output byte for byte. All arithmetic must be exact
decimal arithmetic (Python's `decimal.Decimal`); floating point is not good enough.

## Interface

Python API (`import plainledger`):

- `plainledger.load(path)` reads the journal file `path` (and its includes), checks it completely and returns a
  journal object, or raises `plainledger.LedgerError` for the first problem (see Errors). `str(error)` is
  `FILE:LINE: MESSAGE`.
- `plainledger.balance_report(journal, depth=None, empty=False, accounts=(), begin=None, end=None)` and
  `plainledger.register_report(journal, accounts=(), begin=None, end=None)` return the report text (every line
  ends with `\n`). `accounts` is a sequence of account names, `begin` and `end` are `datetime.date` objects or
  `None`, `depth` is an integer >= 1 or `None`.

Command line: `python -m plainledger -f JOURNAL balance [--depth N] [--empty] [--begin YYYY-MM-DD]
[--end YYYY-MM-DD] [ACCOUNT ...]` and `python -m plainledger -f JOURNAL register [--begin ...] [--end ...]
[ACCOUNT ...]` print the report on stdout and exit with 0. For a `LedgerError` they print nothing on stdout,
print `error: FILE:LINE: MESSAGE` as one line on stderr and exit with 1.

## Journal format

A journal is a UTF-8 text file read line by line (a trailing `\r` is ignored). The *journal directory* is the
directory of the file given to `load`.

- **Blank line** (empty or only spaces and tabs): ends the current transaction.
- **Comment line**: a line whose first character is `;` or `#`. It is ignored completely and does not end a
  transaction. Elsewhere, a `;` starts a comment that runs to the end of the line; it and the spaces and tabs
  before it are removed before the line is parsed. An indented line that is empty after removing its comment
  is ignored.
- **Include**: `include PATH` at the start of a line (the rest of the line, trimmed, is PATH; it may contain
  spaces). PATH is relative to the directory of the file that contains the directive. The included file is read
  at this point, as if its lines were inserted here, except that a transaction never continues across a file
  boundary (the directive ends the current transaction, and the end of a file ends its last transaction). The
  same file may be included several times, but not while it is already being read (a cycle).
- **Transaction header**: a line starting with a digit: `DATE [STATUS] [PAYEE]`. DATE is the first whitespace-
  separated word and must be a valid date `YYYY-MM-DD`. STATUS is an optional separate word `*` or `!` (it has no
  effect). PAYEE is the rest of the line with surrounding spaces and tabs removed (possibly empty). The header
  starts a new transaction (ending the current one).
- **Posting**: a line starting with a space or tab, belonging to the current transaction:
  `ACCOUNT[<sep>AMOUNT[ @ PRICE | @@ TOTAL][ = ASSERTED]]` where `<sep>` is a tab or at least two spaces (the
  account ends at the first tab or double space). The parts after the account are separated by spaces or tabs.
  - ACCOUNT: segments separated by `:`. A segment is non-empty, consists of ASCII letters, digits, spaces, `_`,
    `-`, `&`, `'` and `.`, and does not start or end with a space (`Assets:Bank Account:EUR`).
  - AMOUNT, PRICE, TOTAL, ASSERTED: a number, whitespace, a commodity. A number is an optional `-`, digits with
    optional thousands separators (`,` between groups of exactly three digits after a first group of 1-3 digits:
    `1,234,567.5`), and an optional `.` followed by at least one digit. A commodity is an uppercase ASCII letter
    followed by uppercase letters and digits (`USD`, `EUR`, `BTC`, `X2`).
  - `@ PRICE` is a price per unit, `@@ TOTAL` a total price; PRICE/TOTAL must not be negative and must have a
    different commodity than AMOUNT. The posting's *cost* is AMOUNT's number times PRICE in PRICE's commodity,
    or TOTAL with the sign of AMOUNT's number (`-5 AAPL @@ 800 EUR` costs `-800 EUR`; a zero amount costs 0).
  - A posting without AMOUNT (only the account) has an *elided* amount. A balance assertion requires an AMOUNT.

## Balancing

When a transaction ends it is checked. Its *weight* per commodity is the sum over its postings of the cost (for
postings with a price) or the amount (otherwise). A transaction without elided posting must weigh exactly zero
in every commodity. At most one posting may be elided; it receives the negated weight of the other postings, in
each commodity whose weight is not zero (so it can hold several commodities, or none at all if the others weigh
zero). The amounts of postings with a price are recorded in their own commodity (`10 AAPL @ 150 USD` adds
`10 AAPL` to the account, while weighing `1500 USD`).

## Balance assertions

`= ASSERTED` checks an account balance. Transactions are processed sorted by date (transactions with the same
date in journal order) and their postings in written order. After adding a posting with an assertion, the
balance of exactly that account (without sub-accounts) in the commodity of ASSERTED, computed from all postings
processed so far, must equal ASSERTED exactly. Postings listed later in the same transaction are not included.

## Precision and display

Every commodity has a display precision: the number of digits after the decimal point in the first amount of that
commodity in the journal, in reading order (includes read where they appear; within a posting AMOUNT, then
PRICE/TOTAL, then ASSERTED). `1,000.50 USD` gives 2 decimals, `5 USD` gives 0. Reports show amounts rounded
**half to even** to that precision (`2.345` → `2.34`, `2.355` → `2.36`), formatted as an optional `-`, the digits
without thousands separators, a space and the commodity: `-1234.50 USD`. A value that rounds to zero is shown
without minus sign (`0.00 USD`). Internally all values stay exact.

A list of amounts (a balance or running total in several commodities) shows each commodity whose value is not
exactly zero, sorted by commodity name (code point order); if there is none it is the single text `0`.

## Reports

Both reports use the postings that pass the filters: the transaction date is `>= begin` (if given) and `< end`
(if given), and, if any account names are given, the posting's account equals one of them or starts with one of
them followed by `:` (case-sensitive; `Assets` selects `Assets:Bank` but not `AssetsX`). Elided postings count
with the amounts they received.

**Balance report.** The accounts of the selected postings and all their parent accounts form a tree (`A:B:C` has
the parents `A` and `A:B`). Each node's total is the sum of the selected postings of the account and all its
descendants. The output lists the nodes depth first, children sorted by their last segment in code point order
(`Zeta` before `alpha`, `B` before `B C` before `BC`). Each node is printed as its list of amounts, one line per
item, each item right-aligned in a 20 character field (longer items are not cut); the last line continues with two
spaces, two spaces of indentation per level below the top, and the node's last segment:

```
              5 AAPL
         1953.24 USD  Assets
              5 AAPL    Broker
```

`--depth N` prints only nodes up to level N (top level is 1); deeper accounts still count in their ancestors'
totals. Without `--empty`, a node is left out if its total is exactly zero in every commodity (before rounding:
`0.001 USD` with precision 2 is not zero and is shown as `0.00 USD`) and no node below it is printed; with
`--empty` every node within the depth is printed (a zero total shows as `0`). After the nodes comes a line of 20
`-` characters and then the total of all selected postings as a list of amounts, each line right-aligned in 20
characters without a name. With no selected postings the output is just the dash line and `                   0`.

**Register.** One line per selected posting in processing order (by date, same date in journal order, postings in
written order); an elided posting with several commodities gives one line per commodity in commodity name order,
and an elided posting without amount gives no line. The line is
`DATE | PAYEE | ACCOUNT | AMOUNT | RUNNING` where AMOUNT is the posting's amount (displayed as above, also when it is
zero) and RUNNING is the list of amounts of the running total of all lines so far, joined with `, `:

```
2024-01-08 | Buy shares | Assets:Broker | 10 AAPL | 10 AAPL
2024-01-08 | Buy shares | Assets:Bank:Checking | -1501.25 USD | 10 AAPL, -1501.25 USD
```

## Errors

`load` reads the files in order and reports the first problem it meets as `LedgerError(FILE, LINE, MESSAGE)`.
FILE is the path of the file relative to the journal directory with `/` separators (the main journal is its file
name). Problems of a single line are found when the line is read; the checks of a whole transaction run when it
ends, that is at the next line that is blank or not indented (comment lines excepted; the transaction is checked
before that line itself) or at the end of its file, and are reported at the header line. Balance assertions are checked only after all files were
read without problem, in processing order; the first failing one is reported at its posting line. Messages:

| Problem | LINE | MESSAGE |
| --- | --- | --- |
| a line starting with a digit whose first word is not a valid date | the line | `invalid date` |
| any other non-indented line that is not blank, comment, include or header (also `include` without path) | the line | `invalid line` |
| an indented line when there is no current transaction (e.g. after a blank line) | the line | `posting outside transaction` |
| a posting that does not follow the posting syntax (bad account, number, commodity, price, extra words) | the line | `invalid posting` |
| absolute include path, or one that leads outside the journal directory | the directive | `include outside journal directory: PATH` |
| included file does not exist | the directive | `include file not found: PATH` |
| file is already being read | the directive | `include cycle: PATH` |
| header without any posting | the header | `transaction has no postings` |
| two or more elided postings | the header | `more than one posting without an amount` |
| non-zero weight without elided posting | the header | `transaction does not balance: AMOUNTS` |
| failed assertion | the posting | `balance assertion failed for ACCOUNT: expected AMOUNT, actual AMOUNT` |

PATH is written as in the directive. In these messages amounts are exact, not rounded: the value is shown with
the commodity's display precision, or with more decimals if needed to show it exactly (`0.001 USD` for a residual
of 0.001 with precision 2; `5.00 USD` for 5); a zero value shows without minus sign; AMOUNTS lists the non-zero
commodities of the weight sorted by name, joined with `, `. Include checks run in the order of the table (outside,
not found, cycle).
