"""Hidden check for ledger-balance (trusted side).

Expected outputs come from the reference implementation (reference/plainledger), loaded here.  Random journals
are generated from a model (transactions with exact Decimal amounts in reading order); an independent checker
recomputes balances, precisions, rounding and the intended error location from that model and verifies the
reference output against it before a case is accepted.
"""

from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
import importlib.util
import os
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
COMMODITIES = ['USD', 'EUR', 'GBP', 'JPY', 'BTC', 'AAPL', 'VTI', 'X2']
STOCKS = ['AAPL', 'VTI', 'X2']
CURRENCIES = ['USD', 'EUR', 'GBP', 'JPY', 'BTC']
ACCOUNTS = ['Assets:Bank:Checking', 'Assets:Bank:Savings', 'Assets:Bank Account:EUR', 'Assets:Cash', 'Assets:Bank',
            'Assets:Broker', 'Assets:Broker:Retirement', 'Expenses:Food:Groceries', 'Expenses:Food:Dining Out',
            'Expenses:Rent', 'Expenses:alpha', 'Expenses:Zeta', 'Expenses:B', 'Expenses:B C', 'Expenses:BC',
            'Expenses:Travel:2024 Trip', "Expenses:Kids' Stuff", 'Expenses:R&D.Lab-1_x', 'Income:Salary',
            'Income:Dividends', 'Liabilities:Card', 'Equity:Opening', 'assets:lower', 'Zero:Sum:A', 'Zero:Sum:B']
PAYEES = ['Grocery Store', 'Landlord', 'ACME Corp', 'Broker Inc.', '', 'Café #1', 'Transfer', 'Exchange: EUR/USD']
MAIN_NAMES = ['main.journal', 'books.ledger', '2024.journal', 'household.dat']


def _reference():
    name = 'ledger_balance_reference_plainledger'
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, HERE / 'reference' / 'plainledger' / '__init__.py',
            submodule_search_locations=[str(HERE / 'reference' / 'plainledger')])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def run_reference(case):
    """Observation of the reference solution for a case (same shape as the driver's)."""
    ledger = _reference()
    with tempfile.TemporaryDirectory(prefix='ledger-check-') as temporary:
        root = Path(temporary) / 'books'
        for relative, text in case['files'].items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding='utf-8')
        try:
            journal = ledger.load(str(root / case['main']))
        except ledger.LedgerError as error:
            return {'load': ['ERR', 'LedgerError', str(error)], 'results': []}
        results = []
        for op in case['ops']:
            begin = date.fromisoformat(op['begin']) if op.get('begin') else None
            end = date.fromisoformat(op['end']) if op.get('end') else None
            if op['report'] == 'balance':
                text = ledger.balance_report(journal, op.get('depth'), op.get('empty', False),
                                             tuple(op.get('accounts', ())), begin, end)
            else:
                text = ledger.register_report(journal, tuple(op.get('accounts', ())), begin, end)
            results.append(['OK', text])
        return {'load': ['OK'], 'results': results}


def cli_expected(case, observation):
    """Expected [exit code, stdout, stderr] of the command line for a case."""
    if observation['load'][0] == 'ERR':
        return [1, '', f'error: {observation["load"][2]}\n']
    return [0, observation['results'][case['cli_op']][1], '']


# -- independent model checker --------------------------------------------------------------------
def half_even(value, places):
    quantized = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN)
    return abs(quantized) if quantized == 0 else quantized


def shown(value, commodity, precision):
    return f'{half_even(value, precision[commodity]):f} {commodity}'


def amount_list(amounts, precision):
    parts = [shown(amounts[c], c, precision) for c in sorted(amounts) if amounts[c] != 0]
    return parts or ['0']


class Model:
    """Transactions in reading order with resolved amounts, as generated."""

    def __init__(self):
        self.transactions = []   # dict(date, payee, postings=[dict(account, amounts, cost, assertion, elided)])
        self.precision = {}


def check_model(model, observation):
    """Verify the reference's plain balance and register output against the model; raise on mismatch."""
    for transaction in model.transactions:
        weight = {}
        for posting in transaction['postings']:
            source = {posting['cost'][1]: posting['cost'][3]} if posting['cost'] else posting['amounts']
            for commodity, value in source.items():
                weight[commodity] = weight.get(commodity, Decimal(0)) + value
        assert all(value == 0 for value in weight.values()), 'generator produced an unbalanced transaction'
    totals, grand, lines = {}, {}, 0
    for transaction in model.transactions:
        for posting in transaction['postings']:
            parts = posting['account'].split(':')
            for size in range(1, len(parts) + 1):
                node = totals.setdefault(tuple(parts[:size]), {})
                for commodity, value in posting['amounts'].items():
                    node[commodity] = node.get(commodity, Decimal(0)) + value
            for commodity, value in posting['amounts'].items():
                grand[commodity] = grand.get(commodity, Decimal(0)) + value
            lines += len(posting['amounts'])
    balance_text, register_text = observation['results'][0][1], observation['results'][1][1]
    printed, pending, stack = {}, [], []
    body, _, total = balance_text.partition('-' * 20 + '\n')
    for line in body.splitlines():
        amount, separator, label = line[:20], line[20:22], line[22:]
        pending.append(amount.strip())
        if label:
            assert separator == '  '
            level = (len(label) - len(label.lstrip(' '))) // 2
            stack = stack[:level] + [label.strip(' ')]
            printed[tuple(stack)] = pending
            pending = []
    assert not pending
    def visible(path):
        return any(other[:len(path)] == path and any(v != 0 for v in totals[other].values()) for other in totals)
    expected_nodes = {path for path in totals if visible(path)}
    assert set(printed) == expected_nodes, 'balance nodes differ from the model'
    for path, amounts in printed.items():
        assert amounts == amount_list(totals[path], model.precision), f'balance of {path} differs from the model'
    assert [line.strip() for line in total.splitlines()] == amount_list(grand, model.precision)
    register_lines = register_text.splitlines()
    assert len(register_lines) == lines, 'register line count differs from the model'
    if register_lines:
        assert register_lines[-1].rsplit(' | ', 1)[1] == ', '.join(amount_list(grand, model.precision))


# -- random journal generation --------------------------------------------------------------------
def needed_places(value):
    exponent = value.normalize().as_tuple().exponent
    return max(0, -exponent)


def render_number(rng, value, places, grouping):
    text = f'{abs(value):.{places}f}'
    whole, _, fraction = text.partition('.')
    if grouping and len(whole) > 3:
        groups = []
        while len(whole) > 3:
            groups.insert(0, whole[-3:])
            whole = whole[:-3]
        whole = whole + ',' + ','.join(groups)
    text = whole + ('.' + fraction if fraction else '')
    return ('-' if value < 0 else '') + text


class Generator:
    def __init__(self, rng):
        self.rng = rng
        self.model = Model()
        self.lines = []          # rendered lines in reading order: (text, transaction index or None)
        self.places_bias = {c: rng.choice([0, 1, 2, 2, 3]) for c in COMMODITIES}
        self.places_bias['JPY'] = 0
        self.places_bias['BTC'] = rng.choice([4, 8])

    def value(self, commodity, low=-2000, high=2000):
        rng = self.rng
        extra = rng.choice([0, 0, 1, 1, 2])
        places = min(8, self.places_bias[commodity] + extra)
        scale = 10 ** places
        number = Decimal(rng.randint(low * scale, high * scale)) / scale
        if rng.random() < 0.15:  # a tie for half-even rounding
            base = self.places_bias[commodity]
            number = (Decimal(rng.randint(low, high)) + Decimal(rng.randint(0, 99)) / 100).quantize(Decimal(1).scaleb(-base)) \
                + Decimal(5) / (10 ** (base + 1))
        return number if number != 0 else Decimal(1)

    def amount_text(self, value, commodity):
        rng = self.rng
        places = needed_places(value) + rng.choice([0, 0, 0, 1, 2])
        if commodity not in self.model.precision:
            places = needed_places(value) + rng.choice([0, 0, 1])
            self.model.precision[commodity] = places
        return f'{render_number(rng, value, places, rng.random() < 0.4)} {commodity}'

    def transaction(self, day):
        rng = self.rng
        kind = rng.random()
        postings = []
        currency = rng.choice(CURRENCIES[:3]) if rng.random() < 0.8 else rng.choice(CURRENCIES)
        accounts = rng.sample(ACCOUNTS, 4)
        if kind < 0.45:
            for account in accounts[:rng.randint(1, 3)]:
                postings.append({'account': account, 'amounts': {currency: self.value(currency)}, 'cost': None})
        elif kind < 0.6:
            for account in accounts[:rng.randint(2, 3)]:
                commodity = rng.choice(CURRENCIES)
                postings.append({'account': account, 'amounts': {commodity: self.value(commodity)}, 'cost': None})
        elif kind < 0.8:
            stock = rng.choice(STOCKS)
            quantity = Decimal(rng.randint(-40, 60) or 7)
            if rng.random() < 0.3:
                quantity += Decimal(rng.randint(1, 99)) / 100
            price = abs(self.value(currency, 1, 500))
            if rng.random() < 0.5:
                cost = ('@', currency, price, quantity * price)
            else:
                total = abs(self.value(currency, 1, 5000))
                cost = ('@@', currency, total, total if quantity > 0 else -total)
            postings.append({'account': rng.choice(['Assets:Broker', 'Assets:Broker:Retirement']),
                             'amounts': {stock: quantity}, 'cost': cost})
            if rng.random() < 0.3:
                postings.append({'account': 'Expenses:Rent', 'amounts': {currency: abs(self.value(currency, 0, 20))},
                                 'cost': None})
        else:
            value = self.value(currency)
            postings.append({'account': 'Zero:Sum:A', 'amounts': {currency: value}, 'cost': None})
            postings.append({'account': 'Zero:Sum:B', 'amounts': {currency: -value}, 'cost': None})
        weight = {}
        for posting in postings:
            source = {posting['cost'][1]: posting['cost'][3]} if posting['cost'] else posting['amounts']
            for commodity, amount in source.items():
                weight[commodity] = weight.get(commodity, Decimal(0)) + amount
        balancing = rng.choice([a for a in ACCOUNTS if a not in [p['account'] for p in postings]])
        elided = rng.random() < 0.6 or len([c for c, v in weight.items() if v != 0]) > 1
        if elided:
            postings.insert(rng.randint(0, len(postings)), {
                'account': balancing, 'amounts': {c: -v for c, v in weight.items() if v != 0}, 'cost': None,
                'elided': True})
        else:
            for commodity, amount in weight.items():
                if amount != 0 or rng.random() < 0.3:
                    postings.append({'account': balancing, 'amounts': {commodity: -amount}, 'cost': None})
        for posting in postings:
            posting.setdefault('elided', False)
            posting['assertion'] = None
        return {'date': day, 'payee': rng.choice(PAYEES), 'postings': postings,
                'status': rng.choice(['', '', '* ', '! '])}

    def build(self, count):
        rng = self.rng
        start = date(rng.randint(2019, 2025), rng.randint(1, 12), 1)
        transactions = [self.transaction(start + timedelta(days=rng.randint(0, 400))) for _ in range(count)]
        if rng.random() < 0.7:
            transactions.sort(key=lambda item: item['date'] + timedelta(days=rng.randint(-20, 20)))
        self.model.transactions = transactions
        self.add_assertions()
        return transactions

    def add_assertions(self):
        rng = self.rng
        order = sorted(range(len(self.model.transactions)), key=lambda index: (self.model.transactions[index]['date'], index))
        balances = {}
        for index in order:
            for posting in self.model.transactions[index]['postings']:
                account = balances.setdefault(posting['account'], {})
                for commodity, value in posting['amounts'].items():
                    account[commodity] = account.get(commodity, Decimal(0)) + value
                if not posting['elided'] and rng.random() < 0.15:
                    commodity = next(iter(posting['amounts']))
                    if rng.random() < 0.2:
                        commodity = rng.choice(COMMODITIES)
                    posting['assertion'] = (commodity, account.get(commodity, Decimal(0)))

    def render_transaction(self, transaction):
        rng = self.rng
        lines = [f'{transaction["date"].isoformat()} {transaction["status"]}{transaction["payee"]}'
                 + rng.choice(['', '', '  ; header note', ' ;x'])]
        for posting in transaction['postings']:
            indent = rng.choice(['    ', '  ', '\t', ' '])
            text = indent + posting['account']
            if not posting['elided']:
                (commodity, value), = posting['amounts'].items()
                text += rng.choice(['  ', '    ', '\t', '   \t ']) + self.amount_text(value, commodity)
                if posting['cost']:
                    marker, currency, price, _ = posting['cost']
                    text += f' {marker} ' + self.amount_text(price, currency)
                if posting['assertion']:
                    commodity, value = posting['assertion']
                    text += rng.choice([' = ', '  =  ']) + self.amount_text(value, commodity)
            if rng.random() < 0.1:
                text += rng.choice(['  ; memo', '\t;tag:x', ' ; @@ 5 USD'])
            lines.append(text)
            if rng.random() < 0.05:
                lines.append(rng.choice(['    ; indented comment', '; column zero comment', '# hash comment']))
        return lines


class Line:
    __slots__ = ('text',)

    def __init__(self, text):
        self.text = text


class Layout:
    """Files as lists of Line objects in reading order, with the line objects of every transaction."""

    def __init__(self, rng, generator, transactions):
        self.rng = rng
        self.main = rng.choice(MAIN_NAMES)
        self.files = {self.main: []}
        self.parents = {self.main: None}
        self.records = []          # per transaction: (file, header Line, [posting Lines])
        blocks = []
        for transaction in transactions:
            rendered = generator.render_transaction(transaction)
            lines = [Line(text) for text in rendered]
            postings = [line for line, text in zip(lines[1:], rendered[1:]) if not text.lstrip(' \t').startswith(';')
                        and not text.startswith(('#', ';'))]
            blocks.append((lines, postings))
        self.counter = 0
        position = [0]

        def emit(name, depth):
            lines = self.files[name]
            if rng.random() < 0.4:
                lines.append(Line(rng.choice(['; journal ' + name, '# generated', ';'])))
            while position[0] < len(blocks):
                block, postings = blocks[position[0]]
                self.records.append((name, block[0], postings))
                lines.extend(block)
                position[0] += 1
                lines.extend(Line(rng.choice(['', '  ', '\t'])) for _ in range(rng.choice([0, 1, 1, 1, 2])))
                if not lines[-1].text.strip() == '' and rng.random() < 0.5:
                    lines.append(Line(''))
                roll = rng.random()
                if roll < 0.18 and depth < 3 and position[0] < len(blocks):
                    self.counter += 1
                    child = rng.choice(['sub/part%d.journal', 'shared/p%d.ledger', 'p%d.journal', 'sub/deep/x%d.dat']) \
                        % self.counter
                    self.files[child] = []
                    self.parents[child] = name
                    relative = os.path.relpath(child, os.path.dirname(name) or '.').replace(os.sep, '/')
                    lines.append(Line(rng.choice(['include ', 'include\t', 'include  ']) + relative
                                      + rng.choice(['', '  ; note'])))
                    emit(child, depth + 1)
                elif roll < 0.35 and depth > 0:
                    return
        emit(self.main, 0)

    def number(self, target):
        for name, lines in self.files.items():
            for index, line in enumerate(lines):
                if line is target:
                    return name, index + 1
        raise AssertionError('line not found')

    def insert_after(self, anchor, text):
        name, number = self.number(anchor)
        line = Line(text)
        self.files[name].insert(number, line)
        return line

    def texts(self):
        return {name: ''.join(line.text + '\n' for line in lines) for name, lines in self.files.items()}

    def relative_include(self, source, target):
        return os.path.relpath(target, os.path.dirname(source) or '.').replace(os.sep, '/')


def random_ops(rng, transactions):
    days = sorted(transaction['date'] for transaction in transactions)
    begin = days[len(days) // 4].isoformat()
    end = days[3 * len(days) // 4].isoformat()
    prefixes = rng.sample(['Assets', 'Assets:Bank', 'Expenses', 'Expenses:Food', 'Income', 'Zero', 'Assets:Broker',
                           'Expenses:B', 'assets', 'Asset'], 2)
    return [
        {'report': 'balance'},
        {'report': 'register'},
        {'report': 'balance', 'depth': rng.randint(1, 3)},
        {'report': 'balance', 'accounts': prefixes, **({'begin': begin} if rng.random() < 0.5 else {}),
         **({'end': end} if rng.random() < 0.5 else {})},
        {'report': 'register', 'accounts': prefixes[:1], 'begin': begin, **({'end': end} if rng.random() < 0.5 else {})},
        {'report': 'balance', 'empty': True, **({'depth': 2} if rng.random() < 0.5 else {}),
         **({'end': begin} if rng.random() < 0.3 else {})},
    ]


def random_valid_case(rng, name):
    generator = Generator(rng)
    transactions = generator.build(rng.randint(8, 30))
    layout = Layout(rng, generator, transactions)
    case = {'name': name, 'main': layout.main, 'files': layout.texts(), 'ops': random_ops(rng, transactions)}
    observation = run_reference(case)
    if observation['load'][0] != 'OK':
        raise AssertionError(f'{name}: reference rejected a valid journal: {observation["load"]}')
    check_model(generator.model, observation)
    return case


ERROR_KINDS = ['unbalanced', 'two-elided', 'assertion', 'missing-include', 'cycle', 'outside', 'invalid-date',
               'invalid-posting', 'outside-transaction', 'no-postings', 'invalid-line']


def _inject(rng, kind, generator, layout, transactions):
    """Modify the layout; return (file, line, message prefix) of the intended first error, or None."""
    records = layout.records
    if kind == 'unbalanced':
        for index in rng.sample(range(len(records)), len(records)):
            postings = transactions[index]['postings']
            if any(p['elided'] for p in postings):
                continue
            for posting, line in zip(postings, records[index][2]):
                if posting['cost'] is None and posting['assertion'] is None and posting['amounts']:
                    (commodity, value), = posting['amounts'].items()
                    delta = Decimal(rng.choice(['0.001', '1', '-0.01', '100', '0.5']))
                    head, _, _ = line.text.partition(posting['account'])
                    line.text = f'{head}{posting["account"]}  {render_number(rng, value + delta, needed_places(value + delta), False)} {commodity}'
                    return records[index][0], layout.number(records[index][1])[1], 'transaction does not balance: '
        return None
    if kind == 'two-elided':
        for index in rng.sample(range(len(records)), len(records)):
            postings = transactions[index]['postings']
            plain = [line for p, line in zip(postings, records[index][2])
                     if not p['elided'] and p['cost'] is None and p['assertion'] is None]
            needed = 1 if any(p['elided'] for p in postings) else 2
            if len(plain) >= needed:
                for line in rng.sample(plain, needed):
                    line.text = line.text.split('  ')[0].split('\t')[0] if not line.text.startswith(('\t', '  ')) else \
                        line.text[:len(line.text) - len(line.text.lstrip(' \t'))] + \
                        line.text.lstrip(' \t').split('  ')[0].split('\t')[0]
                return records[index][0], layout.number(records[index][1])[1], 'more than one posting without an amount'
        return None
    if kind == 'assertion':
        candidates = [(index, position) for index, transaction in enumerate(transactions)
                      for position, posting in enumerate(transaction['postings']) if posting['assertion']]
        if not candidates:
            return None
        index, position = rng.choice(candidates)
        posting, line = transactions[index]['postings'][position], records[index][2][position]
        commodity, value = posting['assertion']
        base, _, _ = line.text.rpartition('=')
        wrong = value + Decimal(rng.choice(['0.001', '-1', '0.01', '1000']))
        line.text = f'{base}= {render_number(rng, wrong, needed_places(wrong), False)} {commodity}'
        return records[index][0], layout.number(line)[1], f'balance assertion failed for {posting["account"]}: '
    if kind in ('missing-include', 'cycle', 'outside', 'outside-transaction', 'no-postings', 'invalid-line'):
        index = rng.randrange(len(records))
        name, header, postings = records[index]
        anchor = (postings or [header])[-1]
        separator = layout.insert_after(anchor, '')
        if kind == 'missing-include':
            target = rng.choice(['missing.journal', 'sub/none.journal', '../books/nothing.journal'])
            text, message = 'include ' + target, 'include file not found: ' + target
        elif kind == 'cycle':
            ancestors, current = [], name
            while current is not None:
                ancestors.append(current)
                current = layout.parents[current]
            target = layout.relative_include(name, rng.choice(ancestors))
            text, message = 'include ' + target, 'include cycle: ' + target
        elif kind == 'outside':
            depth = name.count('/')
            target = rng.choice(['../' * (depth + 1) + 'other.journal', '/etc/hostname', '../' * (depth + 1) + 'x/y.j'])
            text, message = 'include ' + target, 'include outside journal directory: ' + target
        elif kind == 'outside-transaction':
            text, message = rng.choice(['    Assets:Cash  5 USD', '\tExpenses:Rent', '  Income:Salary  -1 EUR']), \
                'posting outside transaction'
        elif kind == 'no-postings':
            text, message = rng.choice(['2024-05-05 Empty', '2023-01-01 * Nothing here  ; note']), \
                'transaction has no postings'
        else:
            text, message = rng.choice(['Assets:Cash  5 USD', 'P 2024-01-01 USD 1.10 EUR', 'includes other.journal',
                                        'include', 'account Assets:Cash', '*2024-01-01 x']), 'invalid line'
        line = layout.insert_after(separator, text)
        if kind == 'no-postings':
            layout.insert_after(line, '')
        return name, layout.number(line)[1], message
    if kind == 'invalid-date':
        index = rng.randrange(len(records))
        header = records[index][1]
        bad = rng.choice(['2023-02-29', '2024-13-01', '2024-1-05', '2024-04-31', '20240105', '2024-00-10'])
        header.text = bad + header.text[10:]
        return records[index][0], layout.number(header)[1], 'invalid date'
    if kind == 'invalid-posting':
        index = rng.randrange(len(records))
        if not records[index][2]:
            return None
        line = rng.choice(records[index][2])
        indent = line.text[:len(line.text) - len(line.text.lstrip(' \t'))]
        line.text = indent + rng.choice([
            'Assets:Cash  1,23 USD', 'Assets:Cash  5 usd', 'Assets:Broker  5 AAPL @ -3 USD', 'Assets:Broker  5 AAPL @ 3 AAPL',
            'Assets::Cash  5 USD', '(Assets:Cash)  5 USD', 'Assets:Cash  5 USD extra', 'Assets:Cash  .5 USD',
            'Assets:Cash  5. USD', 'Assets:Cash  = 5 USD', 'Assets:Cash  5 USD =', 'Assets:Cash  $5',
            'Assets:Cash  5 USD @@', 'Assets:Cash  +5 USD', 'Assets:Cash  1234,567 USD', 'Assets:Cash  5 1USD'])
        return records[index][0], layout.number(line)[1], 'invalid posting'
    raise AssertionError(kind)


def random_error_case(rng, name, kind):
    while True:
        generator = Generator(rng)
        transactions = generator.build(rng.randint(5, 18))
        layout = Layout(rng, generator, transactions)
        intended = _inject(rng, kind, generator, layout, transactions)
        if intended is None:
            continue
        case = {'name': name, 'main': layout.main, 'files': layout.texts(),
                'ops': [{'report': 'balance'}, {'report': 'register'}]}
        observation = run_reference(case)
        file, line, message = intended
        want = f'{file}:{line}: {message}'
        got = observation['load'][2] if observation['load'][0] == 'ERR' else 'no error'
        if not got.startswith(want):
            raise AssertionError(f'{name}: reference reported {got!r}, the injected error is {want!r}')
        return case


# -- hand-picked cases ----------------------------------------------------------------------------
def _j(*lines):
    return ''.join(line + '\n' for line in lines)


BAL = {'report': 'balance'}
REG = {'report': 'register'}
EMPTY = {'report': 'balance', 'empty': True}

HAND = [
    ('rounding-half-even', {'main.journal': _j(
        '2024-01-01 Start', '  Assets:A  1.00 USD', '  Assets:E  1 JPY', '  Equity', '',
        '2024-01-02 Ties', '  Assets:A  1.345 USD', '  Assets:C  2.355 USD', '  Assets:D  -0.125 USD',
        '  Assets:B  2.5 JPY', '  Assets:F  0.5 JPY', '  Equity')}, [BAL, REG]),
    ('rounding-negative-zero', {'main.journal': _j(
        '2024-01-01 x', '  Assets:Big  10.00 USD', '  Assets:Tiny  -0.004 USD', '  Equity', '',
        '2024-01-02 y', '  Assets:Tiny  0.003 USD', '  Assets:Big', '')}, [BAL, REG, EMPTY]),
    ('precision-from-first-amount', {'main.journal': _j(
        '2024-01-01 a', '  Expenses:X  5 USD', '  Assets:Cash  -5.000 USD', '',
        '2024-01-02 b', '  Expenses:X  3.75 USD', '  Assets:Cash')}, [BAL, REG]),
    ('precision-from-price-and-assertion', {'main.journal': _j(
        '2024-01-01 buy', '  Assets:Broker  3 AAPL @ 1.5 EUR', '  Assets:Cash  -4.50000 EUR', '',
        '2024-01-02 check', '  Assets:Cash  1 GBP = 1.000 GBP', '  Income  -1.00 GBP', '',
        '2024-01-03 more', '  Assets:Cash  0.123 GBP', '  Income')}, [BAL, REG]),
    ('precision-first-in-include', {'main.journal': _j(
        'include parts/first.journal', '2024-02-01 later', '  Expenses:Y  10.12345 USD', '  Assets:Bank'),
        'parts/first.journal': _j('2024-03-01 first', '  Expenses:Y  1.0 USD', '  Assets:Bank')}, [BAL, REG]),
    ('cost-total-negative-quantity', {'main.journal': _j(
        '2024-01-09 Sell', '  Assets:Broker  -5 AAPL @@ 800 EUR', '  Assets:Cash', '',
        '2024-01-10 Buy', '  Assets:Broker  2 AAPL @@ 300.00 EUR', '  Assets:Cash  -300 EUR')}, [BAL, REG]),
    ('cost-unit-elided-rounding', {'main.journal': _j(
        '2024-01-01 Buy', '  Assets:Cash  0.00 USD', '  Assets:Broker  3 VTI @ 33.333 USD', '  Assets:Bank')},
     [BAL, REG]),
    ('cost-zero-quantity', {'main.journal': _j(
        '2024-01-01 Nothing', '  Assets:Broker  0 VTI @@ 50 USD', '  Assets:Cash  0 USD')}, [BAL, REG, EMPTY]),
    ('elided-multi-commodity', {'main.journal': _j(
        '2024-01-01 Mixed', '  Expenses:Travel  10.00 USD', '  Expenses:Food  5.5 EUR', '  Expenses:Fee  1 GBP',
        '  Assets:Wallet  ; pays all')}, [BAL, REG]),
    ('elided-zero-residual', {'main.journal': _j(
        '2024-01-01 Swap', '  Assets:A  5 USD', '  Assets:B  -5 USD', '  Assets:Ghost')},
     [BAL, REG, EMPTY, {'report': 'balance', 'empty': True, 'depth': 1}]),
    ('zero-hiding-exact', {'main.journal': _j(
        '2024-01-01 a', '  Assets:Bank:Main  100.00 USD', '  Assets:Bank:Side  -100.00 USD', '',
        '2024-01-02 b', '  Expenses:Dust  0.001 USD', '  Expenses:Zero  0 USD', '  Equity  -0.001 USD')},
     [BAL, EMPTY, {'report': 'balance', 'depth': 1}, {'report': 'balance', 'depth': 2, 'empty': True}, REG]),
    ('sorting-code-point', {'main.journal': _j(
        '2024-01-01 sort', '  Expenses:alpha  1 USD', '  Expenses:Zeta  1 USD', '  Expenses:BC  1 USD',
        '  Expenses:B C  1 USD', '  Expenses:B  1 USD', '  Expenses:B:x  1 USD', '  Expenses:2024  1 USD',
        '  Expenses:_u  1 USD', '  Expenses:a b  1 USD', '  Expenses:Zeta:a  1 USD', '  assets  -10 USD')},
     [BAL, {'report': 'balance', 'depth': 2}]),
    ('account-filter-prefixes', {'main.journal': _j(
        '2024-01-01 a', '  Assets:Bank  1 USD', '  Assets:Bank Account  2 USD', '  AssetsX  4 USD',
        '  Assets  8 USD', '  Income  -15 USD')},
     [{'report': 'balance', 'accounts': ['Assets']}, {'report': 'balance', 'accounts': ['Assets:Bank']},
      {'report': 'register', 'accounts': ['Assets:Bank', 'AssetsX']}, {'report': 'balance', 'accounts': ['assets']},
      {'report': 'balance', 'accounts': ['Asset']}]),
    ('date-filters', {'main.journal': _j(
        '2024-01-31 jan', '  Expenses:A  1 USD', '  Assets', '', '2024-02-01 feb', '  Expenses:A  2 USD', '  Assets',
        '', '2024-02-29 leap', '  Expenses:A  4 USD', '  Assets', '', '2024-03-01 mar', '  Expenses:A  8 USD',
        '  Assets')},
     [{'report': 'balance', 'begin': '2024-02-01', 'end': '2024-03-01'}, {'report': 'register', 'begin': '2024-02-29'},
      {'report': 'register', 'end': '2024-02-01'}, {'report': 'balance', 'begin': '2025-01-01'},
      {'report': 'register', 'begin': '2025-01-01'}]),
    ('assertion-date-order', {'main.journal': _j(
        '2024-03-01 later in time', '  Assets:Cash  10 USD = 15 USD', '  Income', '',
        '2024-01-01 earlier in time', '  Assets:Cash  5 USD = 5 USD', '  Income')}, [BAL, REG]),
    ('assertion-same-transaction-order', {'main.journal': _j(
        '2024-01-01 two postings', '  Assets:Cash  5 USD = 5 USD', '  Assets:Cash  2 USD = 7 USD', '  Income',
        '', '2024-01-01 same day', '  Assets:Cash  -7 USD = 0 USD', '  Income')}, [BAL, REG]),
    ('assertion-excludes-subaccounts', {'main.journal': _j(
        '2024-01-01 a', '  Assets  1 USD = 1 USD', '  Assets:Bank  5 USD = 5 USD', '  Assets  2 EUR = 0 GBP',
        '  Equity')}, [BAL, REG]),
    ('comments-everywhere', {'main.journal': _j(
        '; leading comment', '# hash comment', '2024-01-01 * Coffee ; with comment', '    ; indented comment',
        '  Expenses:Coffee  3.50 USD  ; price: 3.50', '; column-zero comment inside the transaction',
        '  Assets:Cash  ; @@ 1 EUR is ignored', '', '#2024-01-02 not a transaction',
        '2024-01-02 Tea;comment right after payee', '\tExpenses:Tea\t1.25 USD', '\tAssets:Cash')}, [BAL, REG]),
    ('header-without-blank-line', {'main.journal': _j(
        '2024-01-01 one', '  Expenses:A  1 USD', '  Assets', '2024-01-02 two', '  Expenses:B  2 USD', '  Assets')},
     [BAL, REG]),
    ('status-and-payee-forms', {'main.journal': _j(
        '2024-01-01 *Star Shop', '  Expenses:A  1 USD', '  Assets', '', '2024-01-02 ! ', '  Expenses:B  1 USD',
        '  Assets', '', '2024-01-03\t*\tTabbed  Payee  ', '  Expenses:C  1 USD', '  Assets', '', '2024-01-04',
        '  Expenses:D  1 USD', '  Assets', '', '2024-01-05 * * double', '  Expenses:E  1 USD', '  Assets')},
     [REG]),
    ('thousands-and-tabs', {'main.journal': _j(
        '2024-01-01 big', '\tAssets:Bank Account\t1,234,567.891 USD', '  Liabilities:Loan    -1234567.891 USD',
        '', '2024-01-02 small', ' Assets:Bank Account \t 0.009 USD', ' Equity')}, [BAL, REG]),
    ('include-twice-and-spaces', {'main.journal': _j(
        'include sub dir/a b.journal', 'include sub dir/a b.journal', '2024-01-05 own', '  Expenses:Own  1 EUR',
        '  Assets'), 'sub dir/a b.journal': _j('2024-01-01 shared', '  Expenses:Shared  2 EUR', '  Assets')},
     [BAL, REG]),
    ('include-relative-nested', {'books.journal': _j(
        'include years/2024.journal', '2024-06-01 top', '  Expenses:Top  1 USD', '  Assets'),
        'years/2024.journal': _j('include ../common/opening.journal', '2024-02-01 year', '  Expenses:Year  2 USD',
                                 '  Assets'),
        'common/opening.journal': _j('2024-01-01 opening', '  Assets  100.00 USD', '  Equity')}, [BAL, REG]),
    ('crlf-line-endings', {'main.journal': '2024-01-01 crlf\r\n  Expenses:A  1.5 USD\r\n  Assets\r\n\r\n'},
     [BAL, REG]),
    ('empty-journal', {'main.journal': _j('; nothing here', '')}, [BAL, REG, EMPTY]),
    ('transaction-at-end-without-newline', {'main.journal': '2024-01-01 a\n  Expenses:A  1 USD\n  Assets'}, [BAL]),
    ('long-amounts', {'main.journal': _j(
        '2024-01-01 a', '  Assets:Vault  123456789012345678.5 GBP', '  Equity')}, [BAL, REG]),
]

ERROR_HAND = [
    ('error-residual-exact', {'main.journal': _j('2024-01-01 a', '  Expenses:A  1.00 USD', '  Assets  -0.999 USD')}),
    ('error-residual-padded', {'main.journal': _j('2024-01-01 a', '  Expenses:A  1.00 USD', '  Assets  4.00 USD')}),
    ('error-residual-multi', {'main.journal': _j('2024-01-01 a', '  Expenses:A  1 USD', '  Expenses:B  2.0 EUR',
                                                 '  Assets  -1 USD', '  Assets  -1 EUR', '  Assets  3 BTC')}),
    ('error-residual-with-cost', {'main.journal': _j('2024-01-01 a', '  Assets:Broker  3 AAPL @ 10.00 USD',
                                                     '  Assets:Cash  -30.01 USD')}),
    ('error-total-cost-sign', {'main.journal': _j('2024-01-01 a', '  Assets:Broker  -2 AAPL @@ 10 USD',
                                                  '  Assets:Cash  -10 USD')}),
    ('error-two-elided', {'main.journal': _j('2024-01-01 ok', '  A  1 USD', '  B', '', '2024-01-02 bad', '  A  1 USD',
                                             '  B', '  C')}),
    ('error-assertion-zero-actual', {'main.journal': _j('2024-01-01 a', '  Assets:Cash  5.00 USD', '  Income', '',
                                                        '2024-01-02 b', '  Assets:Cash  -5 USD = 0.01 USD',
                                                        '  Income')}),
    ('error-assertion-file-order-trap', {'main.journal': _j(
        '2024-03-01 later', '  Assets:Cash  10 USD', '  Income', '',
        '2024-01-01 earlier', '  Assets:Cash  5 USD = 15 USD', '  Income')}),
    ('error-assertion-in-include', {'main.journal': _j('include sub/x.journal'),
                                    'sub/x.journal': _j('', '2024-01-01 a', '  Assets  1 EUR = 2 EUR', '  Income')}),
    ('error-parse-before-assertion', {'main.journal': _j(
        '2024-01-01 a', '  Assets  1 EUR = 3 EUR', '  Income', '', '2024-01-02 b', '  Assets  1 eur', '  Income')}),
    ('error-first-problem-wins', {'main.journal': _j(
        '2024-01-01 unbalanced', '  A  1 USD', '  B  1 USD', '2024-13-01 bad date', '  A  1 USD', '  B')}),
    ('error-invalid-date-feb-30', {'main.journal': _j('2024-02-30 a', '  A  1 USD', '  B')}),
    ('error-price-directive', {'main.journal': _j('P 2024-01-01 USD 0.9 EUR', '2024-01-01 a', '  A  1 USD', '  B')}),
    ('error-account-directive', {'main.journal': _j('2024-01-01 a', '  A  1 USD', '  B', 'account A')}),
    ('error-posting-after-blank', {'main.journal': _j('2024-01-01 a', '  A  1 USD', '  B  -1 USD', '', '  C  1 USD')}),
    ('error-posting-at-file-start', {'main.journal': _j('include x.journal'), 'x.journal': _j('  A  1 USD')}),
    ('error-blank-splits-transaction', {'main.journal': _j('2024-01-01 a', '  A  1 USD', '', '  B  -1 USD')}),
    ('error-no-postings-at-end', {'main.journal': _j('2024-01-01 a', '  A  1 USD', '  B', '2024-01-02 empty')}),
    ('error-double-space-in-account', {'main.journal': _j('2024-01-01 a', '  Assets:My  Bank  5 USD', '  B')}),
    ('error-negative-price', {'main.journal': _j('2024-01-01 a', '  A  5 AAPL @ -1 USD', '  B')}),
    ('error-price-same-commodity', {'main.journal': _j('2024-01-01 a', '  A  5 USD @@ 6 USD', '  B')}),
    ('error-bad-thousands', {'main.journal': _j('2024-01-01 a', '  A  12,34.00 USD', '  B')}),
    ('error-assertion-without-amount', {'main.journal': _j('2024-01-01 a', '  A  1 USD', '  B  = 0 USD')}),
    ('error-include-missing', {'main.journal': _j('2024-01-01 a', '  A  1 USD', '  B', 'include nope/none.journal')}),
    ('error-include-cycle-self', {'main.journal': _j('include a.journal'), 'a.journal': _j('include ./a.journal')}),
    ('error-include-cycle-parent', {'main.journal': _j('include sub/a.journal'),
                                    'sub/a.journal': _j('include ../main.journal')}),
    ('error-include-outside', {'main.journal': _j('include sub/a.journal'),
                               'sub/a.journal': _j('include ../../escape.journal')}),
    ('error-include-absolute', {'main.journal': _j('include /etc/hostname')}),
    ('error-include-directory', {'main.journal': _j('include sub'), 'sub/a.journal': _j('')}),
    ('error-include-no-path', {'main.journal': _j('include   ')}),
]


def _hand_cases(rng):
    cases = []
    for name, files, ops in HAND:
        cases.append({'name': name, 'main': next(iter(files)), 'files': files, 'ops': ops})
    for name, files in ERROR_HAND:
        cases.append({'name': name, 'main': next(iter(files)), 'files': files, 'ops': [BAL, REG]})
    return cases


def _cli_cases(rng):
    cases = []
    for index, (options, error) in enumerate([(['balance'], False), (['balance', '--depth', '2', '--empty'], False),
                                              (['register', 'Assets', '--begin', 'BEGIN'], False),
                                              (['balance', 'Expenses', 'Income', '--end', 'END'], False),
                                              (['register'], True), (['balance', '--depth', '1'], True)]):
        if error:
            case = random_error_case(rng, f'cli-error-{index}', rng.choice(['unbalanced', 'assertion', 'invalid-posting']))
        else:
            case = random_valid_case(rng, f'cli-report-{index}')
        options = [option.replace('BEGIN', '2020-01-01').replace('END', '2021-06-30') for option in options]
        report = {'report': options[0]}
        accounts = [option for option in options[1:] if not option.startswith('--') and option[0].isalpha()]
        if accounts:
            report['accounts'] = accounts
        if '--depth' in options:
            report['depth'] = int(options[options.index('--depth') + 1])
        if '--empty' in options:
            report['empty'] = True
        for flag in ('--begin', '--end'):
            if flag in options:
                report[flag[2:]] = options[options.index(flag) + 1]
        case['ops'] = [report]
        case['cli'] = options
        case['cli_op'] = 0
        cases.append(case)
    return cases


VALID_RANDOM = 110
ERROR_RANDOM = 66


def build(rng):
    cases = _hand_cases(rng) + _cli_cases(rng)
    cases += [random_valid_case(rng, f'random-journal-{index:03d}') for index in range(VALID_RANDOM)]
    for index in range(ERROR_RANDOM):
        kind = ERROR_KINDS[index % len(ERROR_KINDS)]
        cases.append(random_error_case(rng, f'random-error-{kind}-{index:02d}', kind))
    expected = {}
    for case in cases:
        observation = run_reference(case)
        if 'cli' in case:
            observation['cli'] = cli_expected(case, observation)
        expected[case['name']] = observation
    _assert_known_outputs(expected)
    return cases, expected, {}


def _assert_known_outputs(expected):
    width = 20
    def lines(*rows):
        return ''.join(row + '\n' for row in rows)
    checks = {
        'rounding-half-even': lines(
            f'{"4 JPY":>{width}}', f'{"4.58 USD":>{width}}  Assets', f'{"2.34 USD":>{width}}    A',
            f'{"2 JPY":>{width}}    B', f'{"2.36 USD":>{width}}    C', f'{"-0.12 USD":>{width}}    D',
            f'{"1 JPY":>{width}}    E', f'{"0 JPY":>{width}}    F', f'{"-4 JPY":>{width}}',
            f'{"-4.58 USD":>{width}}  Equity', '-' * width, f'{"0":>{width}}'),
        'rounding-negative-zero': lines(
            f'{"10.00 USD":>{width}}  Assets', f'{"10.00 USD":>{width}}    Big', f'{"0.00 USD":>{width}}    Tiny',
            f'{"-10.00 USD":>{width}}  Equity', '-' * width, f'{"0":>{width}}'),
        'cost-unit-elided-rounding': lines(
            f'{"-100.00 USD":>{width}}', f'{"3 VTI":>{width}}  Assets', f'{"-100.00 USD":>{width}}    Bank',
            f'{"3 VTI":>{width}}    Broker', '-' * width, f'{"-100.00 USD":>{width}}', f'{"3 VTI":>{width}}'),
    }
    for name, text in checks.items():
        got = expected[name]['results'][0][1]
        if got != text:
            raise AssertionError(f'{name}: reference output differs from the hand-computed one:\n{got}')
    messages = {
        'error-residual-exact': 'main.journal:1: transaction does not balance: 0.001 USD',
        'error-residual-padded': 'main.journal:1: transaction does not balance: 5.00 USD',
        'error-residual-multi': 'main.journal:1: transaction does not balance: 3 BTC, 1.0 EUR',
        'error-total-cost-sign': 'main.journal:1: transaction does not balance: -20 USD',
        'error-assertion-zero-actual': 'main.journal:6: balance assertion failed for Assets:Cash: expected 0.01 USD, '
                                       'actual 0.00 USD',
        'error-assertion-file-order-trap': 'main.journal:6: balance assertion failed for Assets:Cash: expected 15 USD, '
                                           'actual 5 USD',
        'error-first-problem-wins': 'main.journal:1: transaction does not balance: 2 USD',
        'error-include-cycle-parent': 'sub/a.journal:1: include cycle: ../main.journal',
        'error-parse-before-assertion': 'main.journal:6: invalid posting',
    }
    for name, message in messages.items():
        got = expected[name]['load']
        if got != ['ERR', 'LedgerError', message]:
            raise AssertionError(f'{name}: reference reported {got}, expected {message!r}')


def compare(case, observation, expected):
    if not isinstance(observation, dict):
        return 'harness: malformed observation'
    if 'import_error' in observation:
        return 'import: ' + str(observation['import_error'])[:200]
    if 'cli' in case and observation.get('cli') != expected['cli']:
        got = observation.get('cli')
        if isinstance(got, list) and len(got) == 3 and got[0] != expected['cli'][0]:
            return f'cli: wrong exit code {got[0]!r}'
        return f'cli: wrong output {str(got)[:150]}'
    want_load, got_load = expected['load'], observation.get('load')
    if want_load != got_load:
        if want_load[0] == 'OK':
            return f'load: valid journal rejected: {str(got_load)[:150]}'
        if not isinstance(got_load, list) or got_load[:1] != ['ERR']:
            return 'load: invalid journal accepted'
        if got_load[1] != 'LedgerError':
            return f'load: raised {got_load[1]} instead of LedgerError'
        return f'error: wrong error {str(got_load[2])[:150]!r}'
    results = observation.get('results')
    if not isinstance(results, list) or len(results) != len(expected['results']):
        return 'harness: wrong number of results'
    for index, (op, got, want) in enumerate(zip(case['ops'], results, expected['results'])):
        if got != want:
            options = ' '.join(f'{key}={value}' for key, value in op.items() if key != 'report')
            return f'{op["report"]}: wrong output for report {index + 1} ({options}), got {str(got)[:120]!r}'
    return None
