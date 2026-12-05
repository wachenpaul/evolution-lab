"""Command line interface: python -m cronsched {next,prev,check} ..."""

import argparse
import sys

from .errors import CronError
from .schedule import next_times


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m cronsched')
    commands = parser.add_subparsers(dest='command', required=True)
    following = commands.add_parser('next')
    following.add_argument('expression')
    following.add_argument('--from', dest='start', required=True)
    following.add_argument('-n', type=int, default=1)
    args = parser.parse_args(argv)
    try:
        for moment in next_times(args.expression, args.start, args.n):
            print(moment)
    except CronError as error:
        print(error, file=sys.stderr)
        return 1
    return 0
