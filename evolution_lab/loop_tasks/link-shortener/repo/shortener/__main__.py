import argparse
import sys

from .server import make_server


def main():
    parser = argparse.ArgumentParser(prog='shortener')
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--data-dir', required=True)
    parser.add_argument('--admin-token', required=True)
    parser.add_argument('--rate-limit', type=int, default=10)
    parser.add_argument('--rate-window', type=int, default=60)
    args = parser.parse_args()
    server = make_server('127.0.0.1', args.port, args)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)


main()
