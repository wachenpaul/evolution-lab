"""Markdown subset renderer (see the task statement for the exact rules)."""
import re

FENCE = '```'
HEADING = re.compile(r'(#{1,6}) +(\S.*)')
BULLET = re.compile(r'[-*] +(\S.*)')
NUMBERED = re.compile(r'[0-9]+\. +(\S.*)')
LANGUAGE = re.compile(r'[A-Za-z0-9_+-]+')


def escape(text):
    return (text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')
            .replace("'", '&#x27;'))


def inline(text, links=True):
    out = []
    i, n = 0, len(text)
    while i < n:
        char = text[i]
        if char == '`':
            j = text.find('`', i + 1)
            if j > i + 1:
                out.append('<code>%s</code>' % escape(text[i + 1:j]))
                i = j + 1
                continue
        elif text.startswith('**', i):
            j = text.find('**', i + 2)
            if j > i + 2:
                out.append('<strong>%s</strong>' % inline(text[i + 2:j], links))
                i = j + 2
            else:
                out.append('**')
                i += 2
            continue
        elif char == '*':
            j = text.find('*', i + 1)
            if j > i + 1:
                out.append('<em>%s</em>' % inline(text[i + 1:j], links))
                i = j + 1
                continue
        elif char == '_':
            j = text.find('_', i + 1)
            if (i == 0 or not text[i - 1].isalnum()) and j > i + 1 and (j + 1 == n or not text[j + 1].isalnum()):
                out.append('<em>%s</em>' % inline(text[i + 1:j], links))
                i = j + 1
                continue
        elif char == '[' and links:
            j = text.find(']', i + 1)
            if j > i + 1 and text[j + 1:j + 2] == '(':
                k = text.find(')', j + 2)
                url = text[j + 2:k] if k != -1 else ''
                if url and not any(c.isspace() for c in url) and (
                        url.startswith(('http://', 'https://')) or (url.startswith('/') and not url.startswith('//'))):
                    out.append('<a href="%s" rel="noopener noreferrer">%s</a>' % (escape(url), inline(text[i + 1:j], False)))
                    i = k + 1
                    continue
        out.append(escape(char))
        i += 1
    return ''.join(out)


def render(source):
    lines = source.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    blocks, paragraph, items, kind = [], [], [], None

    def flush():
        nonlocal paragraph, items, kind
        if paragraph:
            blocks.append('<p>%s</p>' % inline('\n'.join(paragraph)))
        if items:
            blocks.append('<%s>%s</%s>' % (kind, ''.join('<li>%s</li>' % inline(item) for item in items), kind))
        paragraph, items, kind = [], [], None

    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if not line.strip():
            flush()
        elif line.startswith(FENCE):
            flush()
            info = line[3:].strip()
            body = []
            while index < len(lines) and lines[index].rstrip() != FENCE:
                body.append(lines[index])
                index += 1
            index += 1
            attribute = ' class="language-%s"' % info if LANGUAGE.fullmatch(info) else ''
            blocks.append('<pre><code%s>%s</code></pre>' % (attribute, escape('\n'.join(body))))
        elif HEADING.fullmatch(line.rstrip()):
            flush()
            match = HEADING.fullmatch(line.rstrip())
            blocks.append('<h%d>%s</h%d>' % (len(match.group(1)), inline(match.group(2).strip()), len(match.group(1))))
        elif BULLET.fullmatch(line.rstrip()) or NUMBERED.fullmatch(line.rstrip()):
            bullet = BULLET.fullmatch(line.rstrip())
            match = bullet or NUMBERED.fullmatch(line.rstrip())
            wanted = 'ul' if bullet else 'ol'
            if kind != wanted:
                flush()
                kind = wanted
            items.append(match.group(1).strip())
        else:
            if items:
                flush()
            paragraph.append(line.strip())
    flush()
    return '\n'.join(blocks)
