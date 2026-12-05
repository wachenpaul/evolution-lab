"""A deterministic stand-in for an OpenAI-compatible engine, used by the benchmark tests.

It answers the synthetic probe fixtures correctly, reports usage and starts a
helper child process so that tests can check that the whole process tree stops.
"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request


def answer(prompt):
    ticket = re.search(r'T-\d{6}', prompt).group()
    rows = re.search(r'i=1 through (\d+)', prompt)
    if rows:
        return '\n'.join(f'{ticket},{i:04d},{i * i}' for i in range(1, int(rows.group(1)) + 1))
    return ticket + (':30' if 'sum(x*x' in prompt else ':C')


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'

    def log_message(self, *args):
        pass

    def authorized(self):
        if self.server.api_key and self.headers.get('Authorization') != 'Bearer ' + self.server.api_key:
            self.send_response(401)
            self.end_headers()
            return False
        return True

    def do_GET(self):
        if not self.authorized():
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps({'data': [{'id': self.server.model}]}).encode())

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if not self.authorized():
            return
        prompt = request['messages'][0]['content']
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()

        def emit(delta=None, finish=None, usage=None):
            body = {'model': self.server.model,
                    'choices': [] if usage else [{'index': 0, 'delta': delta or {}, 'finish_reason': finish}]}
            if usage:
                body['usage'] = usage
            self.wfile.write(('data: ' + json.dumps(body) + '\n\n').encode())
            self.wfile.flush()

        time.sleep(self.server.delay)
        ticket = re.search(r'T-\d{6}', prompt).group()
        if request.get('tools'):
            emit({'tool_calls': [{'index': 0, 'id': 'call-' + ticket, 'function': {
                'name': 'record_ticket', 'arguments': json.dumps({'ticket': ticket})}}]})
            emit(finish='tool_calls')
            tokens = 12
        else:
            emit({'reasoning_content': 'Plan the rows.'})
            text = answer(prompt)
            for line in text.splitlines(keepends=True):
                emit({'content': line})
            emit(finish='stop')
            tokens = max(1, len(text) // 4)
        emit(usage={'prompt_tokens': len(prompt) // 4, 'completion_tokens': tokens})
        self.wfile.write(b'data: [DONE]\n\n')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int)
    parser.add_argument('--model')
    parser.add_argument('--api-key-file', help='print the key in this file at start and require it')
    parser.add_argument('--detach', metavar='PID_FILE', help='start the server in the background and return')
    parser.add_argument('--stop', metavar='PID_FILE', help='stop a detached server and return')
    parser.add_argument('--load-seconds', type=float, default=0.2)
    parser.add_argument('--delay', type=float, default=0.01)
    parser.add_argument('--child-pid-file')
    parser.add_argument('--fail', action='store_true')
    args = parser.parse_args()
    if args.stop:
        os.kill(int(Path(args.stop).read_text()), signal.SIGTERM)
        return
    if args.detach:
        argv = [arg for arg in sys.argv if arg not in ('--detach', args.detach)]
        server = subprocess.Popen([sys.executable, *argv], start_new_session=True,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        Path(args.detach).write_text(str(server.pid))
        while True:
            try:
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f'http://127.0.0.1:{args.port}/v1/models', timeout=1)
            except urllib.error.HTTPError:
                break
            except OSError:
                if server.poll() is not None:
                    raise SystemExit(5)
                time.sleep(0.05)
                continue
            break
        print('serving in the background', flush=True)
        return
    api_key = Path(args.api_key_file).read_text().strip() if args.api_key_file else None
    if api_key:
        print(f'API Key:      {api_key}', flush=True)
    if args.child_pid_file:
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])
        Path(args.child_pid_file).write_text(str(child.pid))
    time.sleep(args.load_seconds)
    if args.fail:
        print('synthetic load failure', flush=True)
        raise SystemExit(4)
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.model = args.model
    server.delay = args.delay
    server.api_key = api_key
    print('ready', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
