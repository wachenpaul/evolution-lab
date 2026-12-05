"""Command line: python -m plainledger -f JOURNAL {balance,register} [options] [ACCOUNT ...]"""

import argparse
from datetime import date
import sys

from .errors import LedgerError
from .journal import load
from .reports import balance_report, register_report


def build_parser():
    parser = argparse.ArgumentParser(prog='python -m plainledger')
    parser.add_argument('-f', '--file', required=True)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('balance', 'register'):
        command = commands.add_parser(name)
        command.add_argument('accounts', nargs='*')
        command.add_argument('--begin', type=date.fromisoformat)
        command.add_argument('--end', type=date.fromisoformat)
        if name == 'balance':
            command.add_argument('--depth', type=int)
            command.add_argument('--empty', action='store_true')
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        journal = load(args.file)
    except LedgerError as error:
        print(f'error: {error}', file=sys.stderr)
        return 1
    if args.command == 'balance':
        output = balance_report(journal, args.depth, args.empty, args.accounts, args.begin, args.end)
    else:
        output = register_report(journal, args.accounts, args.begin, args.end)
    sys.stdout.write(output)
    return 0
