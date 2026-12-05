import argparse
import signal
import sys

from .server import make_server


def main():
    parser = argparse.ArgumentParser(prog='notes')
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--data-dir', required=True)
    parser.add_argument('--now', default=None, help='freeze the clock at this ISO time (test mode)')
    args = parser.parse_args()
    server = make_server('127.0.0.1', args.port, args.data_dir, args.now)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


main()
