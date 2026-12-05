"""Markdown rendering. Only paragraphs and **bold** are supported so far."""
import html
import re


def render(source):
    blocks = [b for b in re.split(r'\n\s*\n', source.replace('\r\n', '\n')) if b.strip()]
    out = []
    for block in blocks:
        text = html.escape(block.strip(), quote=False)
        text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', text)
        out.append('<p>%s</p>' % text)
    return '\n'.join(out)
