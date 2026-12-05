import argparse
import signal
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
    server = make_server('127.0.0.1', args.port, args.data_dir, args.admin_token, args.rate_limit, args.rate_window)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


main()
