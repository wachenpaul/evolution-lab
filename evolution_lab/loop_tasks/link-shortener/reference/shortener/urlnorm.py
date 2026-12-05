"""URL validation and normalization (exact rules of the task statement)."""
import re

UNRESERVED = set('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~')
SAFE = UNRESERVED | set("!$&'()*+,;=:@/?")
LABEL = re.compile(r'[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?')


def encode(text):
    """Percent-normalization of path and query. Returns None for a malformed escape."""
    out, i = [], 0
    while i < len(text):
        char = text[i]
        if char == '%':
            digits = text[i + 1:i + 3]
            if not re.fullmatch(r'[0-9A-Fa-f]{2}', digits):
                return None
            value = chr(int(digits, 16))
            out.append(value if value in UNRESERVED else '%' + digits.upper())
            i += 3
            continue
        if char in SAFE:
            out.append(char)
        else:
            out.extend('%%%02X' % byte for byte in char.encode('utf-8', 'surrogatepass'))
        i += 1
    return ''.join(out)


def remove_dot_segments(path):
    segments = path.split('/')[1:]
    out = []
    for segment in segments[:-1]:
        if segment == '.':
            continue
        if segment == '..':
            if out:
                out.pop()
            continue
        out.append(segment)
    last = segments[-1]
    if last == '.':
        out.append('')
    elif last == '..':
        if out:
            out.pop()
        out.append('')
    else:
        out.append(last)
    return '/' + '/'.join(out)


def valid_host(host):
    if host.endswith('.'):
        host = host[:-1]
    if not host or len(host) > 253 or not host.isascii():
        return None
    labels = host.split('.')
    if not all(LABEL.fullmatch(label) for label in labels):
        return None
    if all(label.isdigit() for label in labels):
        if len(labels) != 4 or any(len(l) > 1 and l[0] == '0' or int(l) > 255 for l in labels):
            return None
        return host
    if labels[-1].isdigit():
        return None
    return host if '.' in host or host == 'localhost' else None


def normalize(text):
    """Returns (normalized, None) or (None, error_code) with error_code 'too_long' or 'invalid_value'."""
    text = text.strip()
    if len(text) > 2048:
        return None, 'too_long'
    if any(ord(c) <= 0x20 or ord(c) == 0x7f for c in text):
        return None, 'invalid_value'
    match = re.fullmatch(r'(?i:(https?))://(.*)', text, re.S)
    if not match:
        return None, 'invalid_value'
    scheme, rest = match.group(1).lower(), match.group(2)
    rest = rest.split('#', 1)[0]
    cut = min([i for i in (rest.find('/'), rest.find('?')) if i != -1], default=len(rest))
    authority, remainder = rest[:cut], rest[cut:]
    if not authority or '@' in authority or '[' in authority or ']' in authority:
        return None, 'invalid_value'
    host, port = authority, None
    if ':' in authority:
        host, _, digits = authority.rpartition(':')
        if not re.fullmatch(r'[0-9]{1,5}', digits) or not 1 <= int(digits) <= 65535:
            return None, 'invalid_value'
        port = int(digits)
    host = valid_host(host.lower()) if host.isascii() else None
    if host is None:
        return None, 'invalid_value'
    if host.endswith('.'):
        host = host[:-1]
    path, _, query = remainder.partition('?')
    path = encode(path or '/')
    query = encode(query)
    if path is None or query is None:
        return None, 'invalid_value'
    path = remove_dot_segments(path)
    parts = [p for p in query.split('&') if p and not p.split('=', 1)[0].lower().startswith('utm_')]
    result = '%s://%s' % (scheme, host)
    if port is not None and port != {'http': 80, 'https': 443}[scheme]:
        result += ':%d' % port
    result += path
    if parts:
        result += '?' + '&'.join(parts)
    return result, None
