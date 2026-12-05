"""Command line interface: python -m cronsched {next,prev,check} ..."""

import argparse
import sys

from .errors import CronError
from .parser import parse
from .schedule import next_times, prev_time


def build_parser():
    parser = argparse.ArgumentParser(prog='python -m cronsched')
    commands = parser.add_subparsers(dest='command', required=True)
    following = commands.add_parser('next', help='print the next matching times')
    following.add_argument('expression')
    following.add_argument('--from', dest='start', required=True)
    following.add_argument('-n', type=int, default=1)
    previous = commands.add_parser('prev', help='print the previous matching time')
    previous.add_argument('expression')
    previous.add_argument('--from', dest='start', required=True)
    check = commands.add_parser('check', help='validate an expression')
    check.add_argument('expression')
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == 'check':
            parse(args.expression)
            print('ok')
        elif args.command == 'next':
            for moment in next_times(args.expression, args.start, args.n):
                print(moment)
        else:
            moment = prev_time(args.expression, args.start)
            print('none' if moment is None else moment)
    except CronError as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    except ValueError as error:
        print(f'error: {error}', file=sys.stderr)
        return 1
    return 0
