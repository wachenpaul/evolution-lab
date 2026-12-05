"""Reading a journal: transactions and balancing.

Not done yet: includes, @@ total prices, balance assertions, accounts with spaces, comments after
postings, precise error checks.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .amounts import format_amounts, is_commodity, parse_number
from .errors import LedgerError


@dataclass
class Posting:
    account: str
    amounts: dict                 # commodity -> Decimal
    line: int
    cost: tuple = None            # (commodity, Decimal)
    elided: bool = False


@dataclass
class Transaction:
    date: date
    payee: str
    file: str
    line: int
    postings: list = field(default_factory=list)


@dataclass
class Journal:
    transactions: list
    precisions: dict

    def sorted_transactions(self):
        return sorted(self.transactions, key=lambda transaction: transaction.date)


class _Reader:
    def __init__(self):
        self.precisions = {}
        self.transactions = []
        self.current = None

    def read_file(self, path, name):
        with open(path, encoding='utf-8') as handle:
            for number, raw in enumerate(handle, start=1):
                self.read_line(name, number, raw.rstrip('\n'))
        self.finish()

    def finish(self):
        transaction, self.current = self.current, None
        if transaction is None:
            return
        residual = {}
        elided = None
        for posting in transaction.postings:
            if posting.elided:
                elided = posting
                continue
            commodity, value = posting.cost or next(iter(posting.amounts.items()))
            residual[commodity] = residual.get(commodity, Decimal(0)) + value
        residual = {commodity: value for commodity, value in residual.items() if value != 0}
        if elided is not None:
            elided.amounts = {commodity: -value for commodity, value in residual.items()}
        elif residual:
            text = ', '.join(format_amounts(residual, self.precisions))
            raise LedgerError(transaction.file, transaction.line, f'transaction does not balance: {text}')
        self.transactions.append(transaction)

    def read_line(self, name, number, raw):
        if raw.strip() == '':
            self.finish()
            return
        if raw[0] in ';#':
            return
        if raw[0] in ' \t':
            if self.current is None:
                raise LedgerError(name, number, 'posting outside transaction')
            self.current.postings.append(self.parse_posting(name, number, raw.split()))
            return
        self.finish()
        words = raw.split(None, 1)
        try:
            day = date.fromisoformat(words[0])
        except ValueError:
            raise LedgerError(name, number, 'invalid date') from None
        payee = words[1].strip() if len(words) > 1 else ''
        if payee.startswith(('* ', '! ')):
            payee = payee[2:].strip()
        self.current = Transaction(day, payee, name, number)

    def parse_posting(self, name, number, words):
        account = words[0]
        if len(words) == 1:
            return Posting(account, {}, number, elided=True)
        amount = self.amount(words[1:3], name, number)
        cost = None
        if len(words) > 3 and words[3] == '@':
            price = self.amount(words[4:6], name, number)
            cost = (price[0], amount[1] * price[1])
        return Posting(account, {amount[0]: amount[1]}, number, cost=cost)

    def amount(self, words, name, number):
        if len(words) != 2 or not is_commodity(words[1]):
            raise LedgerError(name, number, 'invalid posting')
        parsed = parse_number(words[0])
        if parsed is None:
            raise LedgerError(name, number, 'invalid posting')
        self.precisions[words[1]] = max(self.precisions.get(words[1], 0), parsed[1])
        return words[1], parsed[0]


def load(path):
    """Read and check a journal; raise LedgerError for the first problem."""
    import os
    reader = _Reader()
    reader.read_file(path, os.path.basename(path))
    return Journal(reader.transactions, reader.precisions)
