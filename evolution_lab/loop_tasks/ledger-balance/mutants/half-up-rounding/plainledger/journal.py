"""Reading a journal: includes, transactions, balancing and balance assertions."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
import os

from .amounts import exact, format_amounts, is_commodity, parse_number
from .errors import LedgerError

ACCOUNT_CHARS = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 _-&\'.')


@dataclass
class Posting:
    account: str
    amounts: dict                 # commodity -> Decimal (several only for an elided posting)
    line: int
    cost: tuple = None            # (commodity, Decimal) converted cost, if any
    assertion: tuple = None       # (commodity, Decimal)
    elided: bool = False


@dataclass
class Transaction:
    date: date
    payee: str
    file: str
    line: int
    order: int
    postings: list = field(default_factory=list)


@dataclass
class Journal:
    transactions: list
    precisions: dict

    def sorted_transactions(self):
        return sorted(self.transactions, key=lambda transaction: (transaction.date, transaction.order))


def _strip_comment(text):
    index = text.find(';')
    return (text if index < 0 else text[:index]).rstrip(' \t\r\n')


def _valid_account(name):
    if name == '' or name != name.strip(' '):
        return False
    for segment in name.split(':'):
        if segment == '' or segment != segment.strip(' ') or '  ' in segment:
            return False
        if any(char not in ACCOUNT_CHARS for char in segment):
            return False
    return True


def _parse_date(token):
    if len(token) != 10 or token[4] != '-' or token[7] != '-':
        return None
    parts = token[:4], token[5:7], token[8:]
    if not all(part.isdigit() and part.isascii() for part in parts):
        return None
    try:
        return date(int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError:
        return None


class _Reader:
    def __init__(self, root_file):
        self.root_dir = os.path.dirname(os.path.abspath(root_file))
        self.precisions = {}
        self.transactions = []
        self.stack = []
        self.current = None
        self.order = 0

    def note_precision(self, commodity, places):
        self.precisions.setdefault(commodity, places)

    def error(self, file, line, message):
        return LedgerError(file, line, message)

    def read_file(self, path, display_name):
        self.stack.append(os.path.normcase(os.path.abspath(path)))
        with open(path, encoding='utf-8') as handle:
            lines = handle.read().split('\n')
        for number, raw in enumerate(lines, start=1):
            self.read_line(path, display_name, number, raw.rstrip('\r'))
        self.finish()
        self.stack.pop()

    def finish(self):
        transaction, self.current = self.current, None
        if transaction is None:
            return
        if not transaction.postings:
            raise self.error(transaction.file, transaction.line, 'transaction has no postings')
        elided = [posting for posting in transaction.postings if posting.elided]
        if len(elided) > 1:
            raise self.error(transaction.file, transaction.line, 'more than one posting without an amount')
        residual = {}
        for posting in transaction.postings:
            if posting.elided:
                continue
            if posting.cost is not None:
                commodity, value = posting.cost
                residual[commodity] = residual.get(commodity, Decimal(0)) + value
            else:
                for commodity, value in posting.amounts.items():
                    residual[commodity] = residual.get(commodity, Decimal(0)) + value
        residual = {commodity: value for commodity, value in residual.items() if value != 0}
        if elided:
            elided[0].amounts = {commodity: -value for commodity, value in residual.items()}
        elif residual:
            text = ', '.join(format_amounts(residual, self.precisions, exact))
            raise self.error(transaction.file, transaction.line, f'transaction does not balance: {text}')
        self.transactions.append(transaction)

    def read_line(self, path, name, number, raw):
        if raw.strip(' \t') == '':
            self.finish()
            return
        if raw[0] in ';#':
            return
        if raw[0] in ' \t':
            content = _strip_comment(raw).strip(' \t')
            if content == '':
                return
            if self.current is None:
                raise self.error(name, number, 'posting outside transaction')
            self.current.postings.append(self.parse_posting(name, number, content))
            return
        self.finish()
        text = _strip_comment(raw)
        tokens = text.split()
        if tokens and tokens[0] == 'include':
            self.include(path, name, number, text[len('include'):].strip(' \t'))
            return
        if not tokens or not tokens[0][:1].isdigit():
            raise self.error(name, number, 'invalid line')
        day = _parse_date(tokens[0])
        if day is None:
            raise self.error(name, number, 'invalid date')
        rest = text.strip(' \t')[len(tokens[0]):].strip(' \t')
        if rest[:1] in ('*', '!') and (len(rest) == 1 or rest[1] in ' \t'):
            rest = rest[1:].strip(' \t')
        self.order += 1
        self.current = Transaction(day, rest, name, number, self.order)

    def parse_posting(self, name, number, content):
        cut = len(content)
        for separator in ('\t', '  '):
            index = content.find(separator)
            if 0 <= index < cut:
                cut = index
        account, rest = content[:cut], content[cut:].strip(' \t')
        if not _valid_account(account):
            raise self.error(name, number, 'invalid posting')
        if rest == '':
            return Posting(account, {}, number, elided=True)
        tokens = rest.split()
        amount = self.amount(tokens[0:2], name, number)
        position = 2
        cost = None
        if position < len(tokens) and tokens[position] in ('@', '@@'):
            unit = tokens[position] == '@'
            price = self.amount(tokens[position + 1:position + 3], name, number)
            if price[1] < 0 or price[0] == amount[0]:
                raise self.error(name, number, 'invalid posting')
            quantity = amount[1]
            if unit:
                cost = (price[0], quantity * price[1])
            else:
                cost = (price[0], price[1] if quantity > 0 else -price[1] if quantity < 0 else Decimal(0))
            position += 3
        assertion = None
        if position < len(tokens) and tokens[position] == '=':
            assertion = self.amount(tokens[position + 1:position + 3], name, number)
            position += 3
        if position != len(tokens):
            raise self.error(name, number, 'invalid posting')
        return Posting(account, {amount[0]: amount[1]}, number, cost=cost, assertion=assertion)

    def amount(self, tokens, name, number):
        if len(tokens) != 2 or not is_commodity(tokens[1]):
            raise self.error(name, number, 'invalid posting')
        parsed = parse_number(tokens[0])
        if parsed is None:
            raise self.error(name, number, 'invalid posting')
        self.note_precision(tokens[1], parsed[1])
        return tokens[1], parsed[0]

    def include(self, path, name, number, target):
        if target == '':
            raise self.error(name, number, 'invalid line')
        if os.path.isabs(target):
            raise self.error(name, number, f'include outside journal directory: {target}')
        full = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(path)), target))
        if os.path.commonpath([full, self.root_dir]) != self.root_dir:
            raise self.error(name, number, f'include outside journal directory: {target}')
        if not os.path.isfile(full):
            raise self.error(name, number, f'include file not found: {target}')
        if os.path.normcase(full) in self.stack:
            raise self.error(name, number, f'include cycle: {target}')
        display_name = os.path.relpath(full, self.root_dir).replace(os.sep, '/')
        self.read_file(full, display_name)


def check_assertions(journal):
    balances = {}
    for transaction in journal.sorted_transactions():
        for posting in transaction.postings:
            account = balances.setdefault(posting.account, {})
            for commodity, value in posting.amounts.items():
                account[commodity] = account.get(commodity, Decimal(0)) + value
            if posting.assertion is not None:
                commodity, wanted = posting.assertion
                actual = account.get(commodity, Decimal(0))
                if actual != wanted:
                    raise LedgerError(transaction.file, posting.line,
                                      f'balance assertion failed for {posting.account}: expected '
                                      f'{exact(wanted, commodity, journal.precisions)}, actual '
                                      f'{exact(actual, commodity, journal.precisions)}')


def load(path):
    """Read and check a journal; raise LedgerError for the first problem."""
    reader = _Reader(path)
    reader.read_file(path, os.path.basename(path))
    journal = Journal(reader.transactions, reader.precisions)
    check_assertions(journal)
    return journal
