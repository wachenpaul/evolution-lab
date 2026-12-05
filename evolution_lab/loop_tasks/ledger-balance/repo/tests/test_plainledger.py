import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

import plainledger

REPO = Path(__file__).resolve().parents[1]


def write(tmp_path, files):
    for name, text in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')
    return str(tmp_path / next(iter(files)))


def load(tmp_path, text, **more):
    return plainledger.load(write(tmp_path, {'main.journal': text, **more}))


def test_balance_tree_and_elided_amount(tmp_path):
    journal = load(tmp_path, '2024-01-02 Shop\n  Expenses:Food  12.50 USD\n  Assets:Cash\n')
    assert plainledger.balance_report(journal) == (
        '          -12.50 USD  Assets\n'
        '          -12.50 USD    Cash\n'
        '           12.50 USD  Expenses\n'
        '           12.50 USD    Food\n'
        '--------------------\n'
        '                   0\n')


def test_register_running_total(tmp_path):
    journal = load(tmp_path, '2024-01-02 Shop\n  Expenses:Food  12.50 USD\n  Assets:Cash  -12.50 USD\n')
    assert plainledger.register_report(journal) == (
        '2024-01-02 | Shop | Expenses:Food | 12.50 USD | 12.50 USD\n'
        '2024-01-02 | Shop | Assets:Cash | -12.50 USD | 0\n')


def test_unbalanced_transaction_is_reported_at_header(tmp_path):
    with pytest.raises(plainledger.LedgerError) as error:
        load(tmp_path, '\n2024-01-02 Shop\n  Expenses:Food  12.50 USD\n  Assets:Cash  -12.00 USD\n')
    assert str(error.value) == 'main.journal:2: transaction does not balance: 0.50 USD'


def test_display_rounds_to_first_seen_precision(tmp_path):
    journal = load(tmp_path, '2024-01-02 a\n  Expenses:A  1.00 USD\n  Assets  -1.00 USD\n\n'
                             '2024-01-03 b\n  Expenses:B  1.006 USD\n  Assets\n')
    assert plainledger.register_report(journal, accounts=['Expenses:B']) == (
        '2024-01-03 | b | Expenses:B | 1.01 USD | 1.01 USD\n')


def test_include_is_relative_to_including_file(tmp_path):
    path = write(tmp_path, {'main.journal': 'include sub/a.journal\n',
                            'sub/a.journal': 'include b.journal\n',
                            'sub/b.journal': '2024-01-02 x\n  Expenses:X  1 EUR\n  Assets\n'})
    journal = plainledger.load(path)
    assert plainledger.register_report(journal) == (
        '2024-01-02 | x | Expenses:X | 1 EUR | 1 EUR\n'
        '2024-01-02 | x | Assets | -1 EUR | 0\n')


def test_costs_weigh_in_price_commodity(tmp_path):
    journal = load(tmp_path, '2024-01-02 Buy\n  Assets:Broker  2 AAPL @ 150.00 USD\n'
                             '  Assets:Broker  1 VTI @@ 99.50 USD\n  Assets:Bank\n')
    assert plainledger.balance_report(journal, accounts=['Assets:Bank']) == (
        '         -399.50 USD  Assets\n'
        '         -399.50 USD    Bank\n'
        '--------------------\n'
        '         -399.50 USD\n')


def test_failed_balance_assertion(tmp_path):
    with pytest.raises(plainledger.LedgerError) as error:
        load(tmp_path, '2024-01-02 a\n  Assets:Cash  5.00 USD = 5.00 USD\n  Equity\n\n'
                       '2024-01-03 b\n  Assets:Cash  1.00 USD = 7.00 USD\n  Equity\n')
    assert str(error.value) == 'main.journal:6: balance assertion failed for Assets:Cash: expected 7.00 USD, actual 6.00 USD'


def test_account_names_with_spaces_and_comments(tmp_path):
    journal = load(tmp_path, '2024-01-02 Pay  ; note\n  Assets:Bank Account  -3 USD  ; trailing\n'
                             '  Expenses:Rent & Fees\n')
    assert plainledger.register_report(journal) == (
        '2024-01-02 | Pay | Assets:Bank Account | -3 USD | -3 USD\n'
        '2024-01-02 | Pay | Expenses:Rent & Fees | 3 USD | 0\n')


def test_depth_and_account_filter(tmp_path):
    journal = load(tmp_path, '2024-01-02 a\n  Expenses:Food:Fruit  2 USD\n  Expenses:Foodstuff  1 USD\n  Assets\n')
    assert plainledger.balance_report(journal, depth=2, accounts=['Expenses:Food']) == (
        '               2 USD  Expenses\n'
        '               2 USD    Food\n'
        '--------------------\n'
        '               2 USD\n')


def test_date_filter_end_is_exclusive(tmp_path):
    journal = load(tmp_path, '2024-01-02 a\n  Expenses:A  1 USD\n  Assets\n\n2024-01-05 b\n  Expenses:B  1 USD\n  Assets\n')
    assert plainledger.register_report(journal, accounts=['Expenses'], begin=date(2024, 1, 2), end=date(2024, 1, 5)) == (
        '2024-01-02 | a | Expenses:A | 1 USD | 1 USD\n')


def test_invalid_number_is_an_invalid_posting(tmp_path):
    with pytest.raises(plainledger.LedgerError) as error:
        load(tmp_path, '2024-01-02 a\n  Expenses:A  1,00 USD\n  Assets\n')
    assert str(error.value) == 'main.journal:2: invalid posting'


def test_command_line_example_and_error(tmp_path):
    process = subprocess.run([sys.executable, '-m', 'plainledger', '-f', str(REPO / 'examples' / 'household.journal'),
                              'balance', '--depth', '2'], cwd=REPO, capture_output=True, text=True)
    assert process.returncode == 0, process.stderr
    assert process.stdout.endswith('--------------------\n         -100.00 USD\n               1 VTI\n')
    path = write(tmp_path, {'bad.journal': 'hello\n'})
    process = subprocess.run([sys.executable, '-m', 'plainledger', '-f', path, 'register'], cwd=REPO,
                             capture_output=True, text=True)
    assert (process.returncode, process.stdout, process.stderr) == (1, '', 'error: bad.journal:1: invalid line\n')
