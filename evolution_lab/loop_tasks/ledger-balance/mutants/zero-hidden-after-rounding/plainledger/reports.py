"""Balance and register reports."""

from decimal import Decimal

from .amounts import display, format_amounts

WIDTH = 20


def _included(transaction, posting, accounts, begin, end):
    if begin is not None and transaction.date < begin:
        return False
    if end is not None and transaction.date >= end:
        return False
    return not accounts or any(posting.account == prefix or posting.account.startswith(prefix + ':')
                               for prefix in accounts)


def _add(target, amounts):
    for commodity, value in amounts.items():
        target[commodity] = target.get(commodity, Decimal(0)) + value


def _lines(amounts, precisions, label=None):
    parts = format_amounts(amounts, precisions)
    lines = [f'{part:>{WIDTH}}' for part in parts]
    if label is not None:
        lines[-1] += '  ' + label
    return lines


def _is_zero(amounts):
    return all(value == 0 for value in amounts.values())


def balance_report(journal, depth=None, empty=False, accounts=(), begin=None, end=None):
    totals = {}   # account path tuple -> amounts (including descendants)
    grand = {}
    for transaction in journal.sorted_transactions():
        for posting in transaction.postings:
            if not _included(transaction, posting, accounts, begin, end):
                continue
            segments = tuple(posting.account.split(':'))
            for size in range(1, len(segments) + 1):
                _add(totals.setdefault(segments[:size], {}), posting.amounts)
            _add(grand, posting.amounts)
    children = {}
    for path in totals:
        children.setdefault(path[:-1], []).append(path)

    def render(path):
        """Lines for a node and its subtree, or [] if hidden."""
        below = []
        if depth is None or len(path) < depth:
            for child in sorted(children.get(path, []), key=lambda item: item[-1]):
                below += render(child)
        if not empty and not below and all(Decimal(display(value, commodity, journal.precisions).split()[0]) == 0
                                            for commodity, value in totals[path].items()):
            return []
        return _lines(totals[path], journal.precisions, '  ' * (len(path) - 1) + path[-1]) + below

    output = []
    for top in sorted(children.get((), []), key=lambda item: item[-1]):
        output += render(top)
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
            for commodity in sorted(posting.amounts):
                value = posting.amounts[commodity]
                _add(running, {commodity: value})
                amount = display(value, commodity, journal.precisions)
                total = ', '.join(format_amounts(running, journal.precisions))
                output.append(f'{transaction.date.isoformat()} | {transaction.payee} | {posting.account} | '
                              f'{amount} | {total}')
    return ''.join(line + '\n' for line in output)
