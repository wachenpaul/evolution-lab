"""Minimal egress proxy: CONNECT and plain HTTP to public addresses only.

Each host name is resolved here and the connection goes to the checked
address, so DNS answers that point at private networks are refused too.
"""
import ipaddress
import select
import socket
import socketserver
from urllib.parse import urlsplit


def public(address):
    ip = ipaddress.ip_address(address.split('%')[0])
    return ip.is_global and not ip.is_multicast


def connect(host, port):
    for family, kind, proto, _, address in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        if public(address[0]):
            upstream = socket.socket(family, kind, proto)
            upstream.settimeout(30)
            upstream.connect(address)
            upstream.settimeout(None)
            return upstream
    raise PermissionError('address is not public')


def pipe(a, b):
    sockets = [a, b]
    while True:
        readable, _, failed = select.select(sockets, [], sockets, 600)
        if failed or not readable:
            return
        for source in readable:
            data = source.recv(65536)
            if not data:
                return
            (b if source is a else a).sendall(data)


class Handler(socketserver.StreamRequestHandler):
    def reply(self, status):
        self.wfile.write(f'HTTP/1.1 {status}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n'.encode())

    def handle(self):
        try:
            method, target, version = self.rfile.readline(65536).decode('latin-1').split()
            headers = []
            while True:
                line = self.rfile.readline(65536)
                if line in (b'\r\n', b'\n', b''):
                    break
                headers.append(line)
            if method == 'CONNECT':
                host, _, port = target.rpartition(':')
                upstream = connect(host.strip('[]'), int(port))
                self.wfile.write(b'HTTP/1.1 200 Connection established\r\n\r\n')
            else:
                url = urlsplit(target)
                if url.scheme != 'http' or not url.hostname:
                    return self.reply('400 Bad Request')
                upstream = connect(url.hostname, url.port or 80)
                path = (url.path or '/') + (f'?{url.query}' if url.query else '')
                kept = [h for h in headers if not h.lower().startswith((b'proxy-', b'connection:'))]
                upstream.sendall(f'{method} {path} {version}\r\n'.encode('latin-1') + b''.join(kept)
                                 + b'Connection: close\r\n\r\n')
        except PermissionError:
            return self.reply('403 Forbidden')
        except (OSError, ValueError):
            return self.reply('502 Bad Gateway')
        with upstream:
            pipe(self.connection, upstream)


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == '__main__':
    Server(('0.0.0.0', 3128), Handler).serve_forever()
