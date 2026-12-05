"""Balance and register reports."""

from decimal import Decimal

from .amounts import display, format_amounts

WIDTH = 20


def _included(transaction, posting, accounts, begin, end):
    if begin is not None and transaction.date < begin:
        return False
    if end is not None and transaction.date >= end:
        return False
    return not accounts or any(posting.account.startswith(prefix) for prefix in accounts)


def _add(target, amounts):
    for commodity, value in amounts.items():
        target[commodity] = target.get(commodity, Decimal(0)) + value


def _lines(amounts, precisions, label=None):
    lines = [f'{part:>{WIDTH}}' for part in format_amounts(amounts, precisions)]
    if label is not None:
        lines[-1] += '  ' + label
    return lines


def balance_report(journal, depth=None, empty=False, accounts=(), begin=None, end=None):
    # TODO: depth and empty are ignored so far.
    totals = {}
    grand = {}
    for transaction in journal.sorted_transactions():
        for posting in transaction.postings:
            if not _included(transaction, posting, accounts, begin, end):
                continue
            segments = posting.account.split(':')
            for size in range(1, len(segments) + 1):
                _add(totals.setdefault(':'.join(segments[:size]), {}), posting.amounts)
            _add(grand, posting.amounts)
    output = []
    for account in sorted(totals):
        if all(value == 0 for value in totals[account].values()):
            continue
        level = account.count(':')
        output += _lines(totals[account], journal.precisions, '  ' * level + account.split(':')[-1])
    output.append('-' * WIDTH)
    output += _lines(grand, journal.precisions)
    return ''.join(line + '\n' for line in output)


def register_report(journal, accounts=(), begin=None, end=None):
    running = {}
    output = []
    for transaction in journal.sorted_transactions():
        for posting in transaction.postings:
            if not _included(transaction, posting, accounts, begin, end):
                continue
            for commodity, value in posting.amounts.items():
                _add(running, {commodity: value})
                amount = display(value, commodity, journal.precisions)
                total = ', '.join(format_amounts(running, journal.precisions))
                output.append(f'{transaction.date} | {transaction.payee} | {posting.account} | {amount} | {total}')
    return ''.join(line + '\n' for line in output)
