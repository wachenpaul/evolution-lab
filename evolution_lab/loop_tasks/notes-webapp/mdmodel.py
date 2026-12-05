"""Trusted model of the markdown subset, written independently of the reference solution."""
import re

ESCAPES = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#x27;'}


def esc(text):
    return ''.join(ESCAPES.get(c, c) for c in text)


def try_code(s, i, links):
    end = s.find('`', i + 1)
    if end - i >= 2:
        return '<code>' + esc(s[i + 1:end]) + '</code>', end + 1
    return None


def try_strong(s, i, links):
    end = s.find('**', i + 2)
    if end > i + 2:
        return '<strong>' + inline(s[i + 2:end], links) + '</strong>', end + 2
    return '**', i + 2


def try_star(s, i, links):
    end = s.find('*', i + 1)
    if end > i + 1:
        return '<em>' + inline(s[i + 1:end], links) + '</em>', end + 1
    return None


def try_underscore(s, i, links):
    end = s.find('_', i + 1)
    before_ok = i == 0 or not s[i - 1].isalnum()
    after_ok = end + 1 >= len(s) or not s[end + 1].isalnum()
    if before_ok and after_ok and end - i >= 2:
        return '<em>' + inline(s[i + 1:end], links) + '</em>', end + 1
    return None


def try_link(s, i, links):
    if not links:
        return None
    close = s.find(']', i + 1)
    if close - i < 2 or s[close + 1:close + 2] != '(':
        return None
    stop = s.find(')', close + 2)
    if stop < 0:
        return None
    url = s[close + 2:stop]
    if url == '' or any(ch.isspace() for ch in url):
        return None
    allowed = url.startswith('http://') or url.startswith('https://') or (url[0] == '/' and url[1:2] != '/')
    if not allowed:
        return None
    return '<a href="%s" rel="noopener noreferrer">%s</a>' % (esc(url), inline(s[i + 1:close], False)), stop + 1


def inline(s, links=True):
    parts, i = [], 0
    while i < len(s):
        if s[i] == '`':
            found = try_code(s, i, links)
        elif s.startswith('**', i):
            found = try_strong(s, i, links)
        elif s[i] == '*':
            found = try_star(s, i, links)
        elif s[i] == '_':
            found = try_underscore(s, i, links)
        elif s[i] == '[':
            found = try_link(s, i, links)
        else:
            found = None
        if found is None:
            parts.append(esc(s[i]))
            i += 1
        else:
            parts.append(found[0])
            i = found[1]
    return ''.join(parts)


def classify(line):
    if line.strip() == '':
        return 'blank', None
    if line[:3] == '```':
        return 'fence', line[3:].strip()
    stripped = line.rstrip()
    match = re.match(r'^(#{1,6}) +(\S.*)$', stripped)
    if match:
        return 'heading', (len(match.group(1)), match.group(2).strip())
    match = re.match(r'^[-*] +(\S.*)$', stripped)
    if match:
        return 'ul', match.group(1).strip()
    match = re.match(r'^\d+\. +(\S.*)$', stripped)
    if match:
        return 'ol', match.group(1).strip()
    return 'text', line.strip()


def render(source):
    lines = source.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    kinds = [classify(line) for line in lines]
    out, i = [], 0
    while i < len(lines):
        kind, value = kinds[i]
        if kind == 'blank':
            i += 1
        elif kind == 'fence':
            j = i + 1
            while j < len(lines) and lines[j].rstrip() != '```':
                j += 1
            code = esc('\n'.join(lines[i + 1:j]))
            cls = ' class="language-%s"' % value if re.fullmatch(r'[A-Za-z0-9_+-]+', value) else ''
            out.append('<pre><code%s>%s</code></pre>' % (cls, code))
            i = j + 1
        elif kind == 'heading':
            out.append('<h%d>%s</h%d>' % (value[0], inline(value[1]), value[0]))
            i += 1
        elif kind in ('ul', 'ol'):
            j = i
            items = []
            while j < len(lines) and kinds[j][0] == kind:
                items.append('<li>' + inline(kinds[j][1]) + '</li>')
                j += 1
            out.append('<%s>%s</%s>' % (kind, ''.join(items), kind))
            i = j
        else:
            j = i
            texts = []
            while j < len(lines) and kinds[j][0] == 'text':
                texts.append(kinds[j][1])
                j += 1
            out.append('<p>' + inline('\n'.join(texts)) + '</p>')
            i = j
    return '\n'.join(out)
