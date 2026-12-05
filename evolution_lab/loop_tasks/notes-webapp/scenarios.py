"""API and browser scenarios for notes-webapp."""
import random

import nmodel
from harness import Api, Ui, NOJSON, TAGS, UNI, WORDS

ALL = []


def api_case(function):
    ALL.append((function.__name__.replace('_', '-'), 'api', function))
    return function


def ui_case(function):
    ALL.append((function.__name__.replace('_', '-'), 'ui', function))
    return function


PIECES = ['a', 'b c', 'word', '*', '**', '_', '`', '[', ']', '(', ')', '](', 'http://x.y/z?a=1&b=2', 'https://e.org', '/p',
          '//q', '# ', '## ', '###### ', '####### ', '- ', '* ', '1. ', '12. ', '```', '```py', '```c++ x', '```  js  ', '\n', '\n\n',
          '\r\n', '\r', '<b>', '&', '&amp;', '"', "'", '  ', '\t', 'snake_case', 'x_', '_y', '***', '__', '[l](http://a)',
          '[l](/b)', '[](/c)', '[a](b)', '[a]( http://x)', '#', 'mailto:a@b.c', '[a](https://x.y/a b)', 'é', '\U0001f600',
          '*it*', '**bold**', '`code`', '_em_', '[*a*](/x)', '**a *b* c**', '`a*b*c`', '<script>alert(1)</script>']


def random_markdown(rng, length=None, cr=True):
    pieces = PIECES if cr else [p for p in PIECES if '\r' not in p]
    return ''.join(rng.choice(pieces) for _ in range(length or rng.randint(1, 16)))


# ---------------------------------------------------------------- render


EXAMPLES = [
    '', '\n', '   \n \t \n', 'plain text', 'two\nlines\nhere', '  padded  \n   lines   ', 'para one\n\npara two', '# Title',
    '#Title', '# ', '#   spaced   title   ', '###### six', '####### seven', '## *em* and **strong**', '#\ttab',
    '**bold**', '*italic*', '_italic_', '__not__', '***both***', '**unclosed', '*unclosed', '_unclosed', 'a**b**c',
    'snake_case_word', 'a _b_ c', '_a_b_', '(_a_)', 'x_a_', '_a_x', '*a **b** c*', '**a *b* c**', '** **', '**', '****',
    '*', '**a**b**c**', '`code`', '``', '`a`b`c`', '`unclosed', '`a*b*c` and *d*', '`<b>&"\'`', '**`x`**', '*a`b*c`',
    '[link](http://example.com)', '[link](https://example.com/a?b=1&c=2)', '[rel](/path/x)', '[proto](//evil.com)',
    '[js](javascript:alert(1))', '[mail](mailto:a@b.c)', '[ws](http://a b)', '[empty]()', '[](http://x.y)', '[a](http://x.y',
    '[a]http://x.y', '[a] (http://x.y)', '[*em*](http://x.y)', '[a [b](http://x.y) c](http://z.z)', '[a](http://x.y"q")',
    '[a](http://x.y/<>)', '[[a](/x)](/y)', '[a](/x) [b](/y)', 'text [a](http://x.y) text', '[a](/x(y))',
    '- one\n- two\n- three', '* one\n* two', '- one\n* two', '-one', '- ', '-  spaced', '- a\n\n- b', '- a\nplain\n- b',
    '1. one\n2. two\n10. ten', '1.one', '1. ', '1)  x', '1. a\n- b\n2. c', '- **a**\n- [l](/x)', '1. `c`',
    '```\ncode\n```', '```python\nx = 1 < 2\n```', '```py thon\nx\n```', '```\nunclosed\nlines', '```', '```\n```',
    '```js\n\n\n```', 'before\n```\ncode\n```\nafter', '```\n# not heading\n- not list\n```', '``` \nspace after fence\n```',
    '```\ncode\n``` ', '```\ncode\n ```', '````\nfour\n````', '```C++\nx\n```', '```a_b-c+d\nx\n```', '```é\nx\n```',
    'line one\n# Heading\nline two', 'text\n- item\ntext', 'text\n```\ncode\n```\ntext', '<div>&amp;</div>', 'a < b > c & d',
    'quote " and \' marks', '<script>alert("x")</script>', '&lt;', 'win\r\nline\r\nends', 'old\rmac\rends', 'mixed\r\n\r\n\rend',
    '# a\n\n## b\n\n- c\n\n1. d\n\n```\ne\n```\n\nf', 'éè **日本** \U0001f600', '*a*b*', 'a*b*c', '* a*', '*a *',
    '_a _', '_ a_', '__a__', 'a__b__c', '_a_ _b_', '(_a_)b', '_a_1', '1_a_', '[a](http://x.y) _b_',
]


@api_case
def render_hand_picked_examples(a, rng):
    for text in EXAMPLES:
        a.req('POST', '/api/render', {'markdown': text}, expect=200)
    a.req('POST', '/api/render', {}, expect=422)
    a.req('POST', '/api/render', {'markdown': 5}, expect=422)
    a.req('POST', '/api/render', {'markdown': None}, expect=422)
    a.req('POST', '/api/render', {'markdown': 'x' * 20001}, expect=422)
    a.req('POST', '/api/render', {'markdown': 'x' * 20000}, expect=200)
    a.req('POST', '/api/render', {'markdown': 'x', 'extra': 1}, expect=422)
    a.req('POST', '/api/render', raw='nope', expect=400)
    a.req('POST', '/api/render', raw='[]', expect=400)


def render_fuzz(count, longest):
    def function(a, rng):
        for _ in range(count):
            a.req('POST', '/api/render', {'markdown': random_markdown(rng, rng.randint(1, longest))}, expect=200)
    return function


for number, (count, longest) in enumerate([(80, 8), (80, 14), (70, 24), (60, 40), (50, 60), (50, 90)], start=1):
    ALL.append(('render-fuzz-%d' % number, 'api', render_fuzz(count, longest)))


@api_case
def render_structured_documents(a, rng):
    """Longer, document-like inputs built from valid constructs mixed with noise."""
    blocks = ['# Heading %d', '## Sub *%d*', 'Paragraph with **bold %d** and _em_ and `code %d` and [l](http://x.y/%d).',
              '- item %d\n- item **%d**\n- [x](/%d)', '1. first %d\n2. second %d', '```py\nprint(%d < 2)\n```',
              'two\nline paragraph %d', '    indented %d', '```\nunclosed %d']
    for _ in range(25):
        parts = [rng.choice(blocks).replace('%d', str(rng.randint(1, 99))) for _ in range(rng.randint(2, 8))]
        separator = rng.choice(['\n\n', '\n', '\n\n\n', '\r\n\r\n'])
        a.req('POST', '/api/render', {'markdown': separator.join(parts)}, expect=200)


# ---------------------------------------------------------------- notes API


@api_case
def notes_crud_and_ids(a, rng):
    r = a.req
    r('GET', '/api/notes', expect=200)
    first = a.note('First', 'Body *one*', ['Work', ' home '])
    second = a.note()
    third = a.note(title='T' * 100, body='b' * 50)
    a.clock(delta=5)
    r('GET', '/api/notes/%d' % first['id'], expect=200)
    r('GET', '/api/notes/%d' % second['id'], expect=200)
    r('GET', '/api/notes/999', expect=404)
    r('GET', '/api/notes/0', expect=404)
    r('GET', '/api/notes/99999999999999999999999', expect=404)
    r('PUT', '/api/notes/%d' % first['id'], {'title': 'New', 'version': 1}, expect=200)
    r('PUT', '/api/notes/%d' % first['id'], {'body': '# h', 'tags': ['z', 'a'], 'version': 2}, expect=200)
    r('PUT', '/api/notes/%d' % first['id'], {'version': 3}, expect=200)
    r('GET', '/api/notes', expect=200)
    r('DELETE', '/api/notes/%d' % first['id'], expect=200)
    r('DELETE', '/api/notes/%d' % first['id'], expect=404)
    r('GET', '/api/notes/%d' % first['id'], expect=404)
    r('PUT', '/api/notes/%d' % first['id'], {'version': 4}, expect=404)
    r('PATCH', '/api/notes/%d' % first['id'], {'pinned': True}, expect=404)
    newest = a.note('after delete')
    assert newest['id'] == third['id'] + 1
    r('GET', '/api/notes', expect=200)
    r('DELETE', '/api/notes/%d' % newest['id'], expect=200)
    a.clock(delta=11)
    again = a.note('after deleting the newest')
    assert again['id'] == newest['id'] + 1
    r('GET', '/api/notes/%d' % newest['id'], expect=404)
    r('GET', '/api/notes', expect=200)


@api_case
def notes_validation_matrix(a, rng):
    r = a.req
    r('POST', '/api/notes', raw='{', expect=400)
    r('POST', '/api/notes', raw='', expect=400)
    r('POST', '/api/notes', raw='[1]', expect=400)
    r('POST', '/api/notes', raw='"x"', expect=400)
    r('POST', '/api/notes', raw='null', expect=400)
    for body in ({'title': 1}, {'title': None}, {'title': 'x' * 101}, {'body': 1}, {'body': 'y' * 20001}, {'tags': 'a'},
                 {'tags': None}, {'tags': [1]}, {'tags': ['ok', None]}, {'tags': ['']}, {'tags': ['  ']},
                 {'tags': ['has space']}, {'tags': ['-lead']}, {'tags': ['a' * 21]}, {'tags': ['Bad_Underscore']},
                 {'tags': ['é']}, {'tags': ['t%d' % i for i in range(11)]}, {'tags': ['a' * 20, 'A' * 20]},
                 {'extra': 1}, {'id': 5, 'version': 1}, {'pinned': True}, {'title': 5, 'body': 5, 'tags': 5, 'zz': 1, 'aa': 2},
                 {'title': 'x' * 100, 'body': '', 'tags': []}, {'tags': ['t%d' % i for i in range(10)]},
                 {'tags': ['A', 'a', ' a ']}, {'tags': ['a' * 20]}, {'tags': ['1', '0-0', '9z']}):
        r('POST', '/api/notes', body)
    note = a.note('v', 'b')
    p = '/api/notes/%d' % note['id']
    for body in ({}, {'version': None}, {'version': '1'}, {'version': 1.0}, {'version': True}, {'version': 1, 'x': 1},
                 {'version': 1, 'title': None}, {'version': 1, 'title': 'x' * 101}, {'version': 1, 'tags': ['bad tag']},
                 {'title': 'only'}, {'version': 5, 'title': 'conflict and valid'}, {'version': 5, 'title': 5},
                 {'version': 1, 'pinned': True}, {'version': 1, 'title': 'ok'}):
        r('PUT', p, body)
    r('PUT', p, raw='bad', expect=400)
    for body in ({}, {'pinned': 1}, {'archived': 'yes'}, {'pinned': None}, {'version': 'x'}, {'title': 'x'},
                 {'pinned': True, 'zz': 1, 'version': 1.5}, {'pinned': True, 'version': 99}, {'pinned': True},
                 {'pinned': True, 'version': 2}, {'pinned': True}, {'archived': True, 'pinned': False}):
        r('PATCH', p, body)
    r('PATCH', p, raw='[]', expect=400)
    r('PATCH', p + '9', {'pinned': True}, expect=404)
    r('PATCH', p + '9', raw='x', expect=404)
    r('GET', '/api/notes?archived=2', expect=422)
    r('GET', '/api/notes?archived=', expect=422)
    r('GET', '/api/notes?archived=ALL', expect=422)
    r('GET', '/api/notes?archived=all', expect=200)
    r('GET', '/api/notes?archived=1&tag=%20A%20', expect=200)


@api_case
def tag_normalization_and_filter(a, rng):
    a.note('n1', '', ['  Work ', 'HOME', 'work'])
    a.note('n2', '', ['home', 'Idea-1'])
    a.note('n3', '', [])
    for tag in ('work', 'WORK', ' home ', 'idea-1', 'none', '', 'a b'):
        a.req('GET', '/api/notes?tag=' + __import__('urllib.parse').parse.quote(tag), expect=200)
    a.req('GET', '/api/notes?tag=home&q=n2', expect=200)
    a.req('GET', '/api/notes?tag=home&q=n3', expect=200)
    a.req('GET', '/api/notes?q=%23home', expect=200)
    a.req('GET', '/api/notes?q=%23HOME+-%23work', expect=200)


@api_case
def put_patch_version_rules(a, rng):
    r = a.req
    n = a.note('a', 'b', ['t'])['id']
    p = '/api/notes/%d' % n
    a.clock(delta=30)
    r('PUT', p, {'title': 'x', 'version': 2}, expect=409)
    r('PUT', p, {'title': 'x', 'version': 0}, expect=409)
    r('PUT', p, {'title': 'x', 'version': 1}, expect=200)
    r('PUT', p, {'title': 'x', 'version': 2}, expect=200)  # identical content still bumps
    a.clock(delta=30)
    r('PATCH', p, {'pinned': True, 'version': 3}, expect=200)
    r('PATCH', p, {'pinned': True, 'version': 4}, expect=200)
    r('PATCH', p, {'pinned': True, 'version': 3}, expect=409)
    r('PATCH', p, {'pinned': True}, expect=200)
    r('PATCH', p, {'archived': True}, expect=200)
    r('PATCH', p, {'archived': True, 'pinned': False, 'version': 4}, expect=409)
    r('PATCH', p, {'archived': False, 'pinned': False, 'version': 5}, expect=200)
    r('PATCH', p, {}, expect=200)
    r('PATCH', p, {'version': 6}, expect=200)
    r('PATCH', p, {'version': 5}, expect=409)
    r('PUT', p, {'version': 6, 'tags': ['b', 'a']}, expect=200)
    r('GET', p, expect=200)


@api_case
def list_ordering(a, rng):
    ids = []
    for i in range(7):
        ids.append(a.note('note %d' % i, 'x')['id'])
        if rng.random() < 0.6:
            a.clock(delta=rng.randint(1, 3))
    r = a.req
    r('GET', '/api/notes', expect=200)
    r('PATCH', '/api/notes/%d' % ids[1], {'pinned': True}, expect=200)
    r('PATCH', '/api/notes/%d' % ids[4], {'pinned': True}, expect=200)
    r('GET', '/api/notes', expect=200)
    a.clock(delta=10)
    r('PUT', '/api/notes/%d' % ids[0], {'title': 'edited', 'version': 1}, expect=200)
    r('PUT', '/api/notes/%d' % ids[1], {'title': 'edited pinned', 'version': 2}, expect=200)
    r('GET', '/api/notes', expect=200)
    r('PATCH', '/api/notes/%d' % ids[2], {'archived': True}, expect=200)
    r('GET', '/api/notes', expect=200)
    r('GET', '/api/notes?archived=1', expect=200)
    r('GET', '/api/notes?archived=all', expect=200)
    r('PATCH', '/api/notes/%d' % ids[4], {'pinned': False}, expect=200)
    r('GET', '/api/notes?archived=all', expect=200)
    a.clock(now='2030-05-06T07:08:00Z')  # the clock may go backwards
    r('PUT', '/api/notes/%d' % ids[3], {'title': 'earlier clock', 'version': 1}, expect=200)
    r('GET', '/api/notes', expect=200)


def seeded_notes(a, rng, count):
    pool = WORDS + UNI + ['Alpha', 'ALPHA', 'alphabet', 'a_b', '100%', 'it\'s', 'say "hi"', '#hash', '-dash', 'C++']
    for _ in range(count):
        title = ' '.join(rng.sample(pool, rng.randint(0, 3)))
        body = '\n'.join(' '.join(rng.sample(pool, rng.randint(0, 5))) for _ in range(rng.randint(0, 3)))
        a.note(title, body, rng.sample(TAGS, rng.randint(0, 3)))
        if rng.random() < 0.5:
            a.clock(delta=rng.randint(1, 5))


def search_query(rng):
    pool = WORDS + UNI + ['alpha', 'ALPHA', 'alph', 'a_b', '%', "it's", 'C++', '#', '-', '--x', '"', '""', '#hash', '-dash']
    parts = []
    for _ in range(rng.randint(1, 4)):
        kind = rng.random()
        word = rng.choice(pool)
        if kind < 0.45:
            parts.append(word)
        elif kind < 0.6:
            parts.append('-' + word)
        elif kind < 0.72:
            parts.append('"%s %s"' % (word, rng.choice(pool)))
        elif kind < 0.78:
            parts.append('-"%s"' % word)
        elif kind < 0.9:
            parts.append(rng.choice(['#', '-#', '']) + rng.choice(['#' + t for t in TAGS] + ['#' + t.upper() for t in TAGS]))
        elif kind < 0.95:
            parts.append('"' + word)
        else:
            parts.append(rng.choice(['  ', '\t', '"', '-', '""', '"" a']))
    return rng.choice([' ', '  ', ' \t ']).join(parts)


@api_case
def search_rules_hand_picked(a, rng):
    a.note('Alpha Beta', 'gamma delta', ['work'])
    a.note('Straße nach Rom', 'the STRASSE is long', ['home', 'travel'])
    a.note('ÉCOLE', 'café au lait', ['work', 'idea'])
    a.note('', 'only body alpha', [])
    a.note('say "hi"', "it's 100% a_b C++", ['code'])
    a.note('two words', 'beta\nalpha line', ['work'])
    a.note('-dash start', '#hash inside', ['ref'])
    a.note('İstanbul', 'i̇stanbul trip', ['travel'])
    queries = ['alpha', 'ALPHA', 'alph', 'alpha beta', 'alpha -beta', '-alpha', '"alpha beta"', '"beta alpha"', '"gamma delta"',
               '"beta\nalpha"', 'strasse', 'STRAßE', 'straße', 'école', 'École', 'CAFÉ', 'cafe',
               '#work', '#WORK', '#work alpha', '#work -#idea', '-#work', '#nothing', '#', '# ', '-#', '%', '_', 'a_b', "it's",
               'say "hi"', '"say \\"hi\\""', '"hi"', '""', '"', '"alpha', '"alpha beta', '-"alpha beta"', '-', '--dash', '-dash',
               '"-dash"', '-"-dash"', '#hash', '"#work"', '-#hash', 'c++', 'C++ 100%', '   alpha   ', '\talpha', 'alpha\tbeta',
               'istanbul', 'İSTANBUL', 'i̇stanbul', 'two  words', '"two  words"', '"two words"', 'beta -alpha', 'zzz',
               '-zzz', '-zzz alpha', 'alpha "', '"" alpha', '-"" alpha', 'a b c', '#travel #home', '#travel -#home',
               'trip', 'ROM', 'rom nach', '"nach rom"', '"NACH ROM"', '\U0001f600', '#Work', '#work#home']
    for q in queries:
        a.req('GET', '/api/notes?q=' + __import__('urllib.parse').parse.quote(q, safe=''), expect=200)
    a.req('GET', '/api/notes?q=alpha+beta', expect=200)
    a.req('GET', '/api/notes?q=%C3%A9cole&archived=all', expect=200)
    a.req('GET', '/api/notes?q=&tag=work', expect=200)


def search_random(count):
    def function(a, rng):
        seeded_notes(a, rng, 30)
        for index in range(0, 6):
            note = rng.randint(1, 30)
            a.req('PATCH', '/api/notes/%d' % note, {rng.choice(['pinned', 'archived']): rng.random() < 0.5}, expect=200)
        for _ in range(count):
            q = search_query(rng)
            mode = rng.choice(['0', '1', 'all'])
            a.req('GET', '/api/notes?q=%s&archived=%s' % (__import__('urllib.parse').parse.quote(q, safe=''), mode),
                  expect=200)
    return function


ALL.append(('search-random-1', 'api', search_random(60)))
ALL.append(('search-random-2', 'api', search_random(60)))
ALL.append(('search-random-3', 'api', search_random(60)))


@api_case
def tag_autocomplete_api(a, rng):
    r = a.req
    r('GET', '/api/tags', expect=200)
    for tags in (['work', 'home'], ['work', 'wip'], ['work'], ['wiki', 'wip', 'wiz'], ['home', 'x'], ['wip']):
        a.note('n', '', tags)
    for prefix in ('', 'w', 'W', '%20wi%20', 'wi', 'wip', 'wipx', 'h', 'x', 'q', '-', 'work', 'WORK', '%20', 'w%20'):
        r('GET', '/api/tags?prefix=' + prefix, expect=200)
    for i in range(10):
        a.note('m', '', ['t%d' % i] * 1 + (['t0'] if i % 2 else []))
    r('GET', '/api/tags', expect=200)
    r('GET', '/api/tags?prefix=t', expect=200)
    r('PATCH', '/api/notes/1', {'archived': True}, expect=200)
    r('GET', '/api/tags?prefix=h', expect=200)
    r('DELETE', '/api/notes/3', expect=200)
    r('GET', '/api/tags?prefix=wo', expect=200)
    r('POST', '/api/tags', {}, expect=405)
    r('PUT', '/api/notes', {}, expect=405)


@api_case
def delete_and_undo_boundaries(a, rng):
    r = a.req
    n1, n2, n3 = (a.note('n%d' % i, 'b', ['t']) for i in range(3))
    p = lambda n: '/api/notes/%d' % n['id']  # noqa: E731
    r('POST', p(n1) + '/restore', expect=404)  # not deleted
    r('DELETE', p(n1), expect=200)
    a.clock(delta=9)
    r('POST', p(n1) + '/restore', expect=200)
    r('POST', p(n1) + '/restore', expect=404)  # already restored
    r('GET', '/api/notes', expect=200)
    r('DELETE', p(n2), expect=200)
    a.clock(delta=10)
    r('POST', p(n2) + '/restore', expect=410)
    r('POST', p(n2) + '/restore', expect=410)
    a.clock(delta=-10)
    r('POST', p(n2) + '/restore', expect=200)
    r('DELETE', p(n1), expect=200)
    a.clock(delta=1)
    r('DELETE', p(n3), expect=200)  # replaces the undo slot
    r('POST', p(n1) + '/restore', expect=410)
    r('POST', p(n3) + '/restore', expect=200)
    r('POST', p(n1) + '/restore', expect=410)
    r('POST', '/api/notes/999/restore', expect=404)
    r('POST', p(n3) + '/restore', expect=404)
    r('GET', '/api/notes?archived=all', expect=200)
    a.clock(delta=5)
    r('DELETE', p(n2), expect=200)
    a.clock(delta=1000)
    r('POST', p(n2) + '/restore', expect=410)
    r('GET', p(n2), expect=404)
    r('GET', '/api/tags', expect=200)
    r('POST', p(n2) + '/restore', raw='junk', expect=410)
    r('GET', '/api/notes/%d/restore' % n2['id'], expect=405)


@api_case
def restore_keeps_note_unchanged(a, rng):
    r = a.req
    n = a.note('keep', '# b', ['tag'])
    p = '/api/notes/%d' % n['id']
    a.clock(delta=3)
    r('PUT', p, {'title': 'kept', 'version': 1}, expect=200)
    r('PATCH', p, {'pinned': True}, expect=200)
    r('GET', p, expect=200)
    a.clock(delta=3)
    r('DELETE', p, expect=200)
    a.clock(delta=4)
    r('POST', p + '/restore', expect=200)
    r('GET', '/api/notes', expect=200)
    r('PUT', p, {'title': 'again', 'version': 3}, expect=200)


@api_case
def persistence_across_restarts(a, rng):
    r = a.req
    seeded_notes(a, rng, 12)
    r('PATCH', '/api/notes/2', {'pinned': True}, expect=200)
    r('PATCH', '/api/notes/3', {'archived': True}, expect=200)
    r('PUT', '/api/notes/4', {'title': 'edited', 'body': '**b**', 'version': 1}, expect=200)
    r('DELETE', '/api/notes/5', expect=200)
    r('GET', '/api/notes?archived=all', expect=200)
    r('GET', '/api/tags', expect=200)
    a.restart('term')
    r('GET', '/api/notes?archived=all', expect=200)
    r('GET', '/api/tags', expect=200)
    r('GET', '/api/notes/4', expect=200)
    r('POST', '/api/notes/5/restore', expect=200)
    r('DELETE', '/api/notes/6', expect=200)
    a.clock(delta=4)
    a.restart('kill')
    r('POST', '/api/notes/6/restore', expect=200)
    r('DELETE', '/api/notes/7', expect=200)
    a.restart('kill')
    a.clock(delta=11)
    r('POST', '/api/notes/7/restore', expect=410)
    newest = a.note('after restarts')
    r('DELETE', '/api/notes/%d' % newest['id'], expect=200)
    a.restart('term')
    again = a.note('ids are never reused')
    assert again['id'] == newest['id'] + 1
    a.clock(delta=11)
    r('POST', '/api/notes/%d/restore' % newest['id'], expect=410)
    r('GET', '/api/notes?archived=all', expect=200)


@api_case
def unicode_and_size_limits(a, rng):
    r = a.req
    n = a.note('\U0001f600' * 100, '日' * 20000, ['ok'])
    r('GET', '/api/notes/%d' % n['id'], expect=200)
    r('POST', '/api/notes', {'title': '\U0001f600' * 101}, expect=422)
    r('POST', '/api/notes', {'body': '日' * 20001}, expect=422)
    r('POST', '/api/notes', {'title': 'á' * 60}, expect=422)
    r('POST', '/api/notes', {'title': 'é' * 50, 'body': 'x\u0000y'}, expect=201)
    r('POST', '/api/notes', {'title': 'line1\nline2', 'body': '\ttabbed\r\nwin'}, expect=201)
    r('GET', '/api/notes?q=%F0%9F%98%80', expect=200)
    r('GET', '/api/notes?q=%E6%97%A5', expect=200)


@api_case
def routing_and_methods(a, rng):
    r = a.req
    n = a.note('x')
    for path in ('/api', '/api/', '/api/notes/', '/api/notes/01', '/api/notes/-1', '/api/notes/x', '/api/notes/1/restore/',
                 '/api/note', '/api/render/', '/api/tags/x', '/api/notes/1/other', '/nothing', '/api/test', '/NOTES'):
        r('GET', path, expect=404)
    for method, path in (('PUT', '/api/notes'), ('DELETE', '/api/notes'), ('PATCH', '/api/notes'), ('POST', '/api/notes/1'),
                         ('GET', '/api/notes/1/restore'), ('PUT', '/api/notes/1/restore'), ('GET', '/api/render'),
                         ('DELETE', '/api/tags'), ('PUT', '/api/render'), ('GET', '/api/test/clock'), ('DELETE', '/api/test/clock')):
        r(method, path, expect=405)
    r('GET', '/api/notes?x=1&q=x&q=y', expect=200)
    r('GET', '/api/notes?archived=0&archived=1', expect=200)


@api_case
def clock_endpoint(a, rng):
    r = a.req
    r('POST', '/api/test/clock', {}, expect=422)
    r('POST', '/api/test/clock', {'now': 5}, expect=422)
    r('POST', '/api/test/clock', {'now': '2030-13-01T00:00:00Z'}, expect=422)
    r('POST', '/api/test/clock', {'now': '2030-01-01'}, expect=422)
    r('POST', '/api/test/clock', {'now': '2030-01-01T00:00:00+00:00'}, expect=422)
    r('POST', '/api/test/clock', {'now': '2031-02-03T04:05:06Z', 'x': 1}, expect=422)
    r('POST', '/api/test/clock', raw='nope', expect=400)
    r('POST', '/api/test/clock', {'now': '2031-02-03T04:05:06Z'}, expect=200)
    a.note('stamped')
    r('POST', '/api/test/clock', {'now': '2031-02-03T04:05:06Z'}, expect=200)
    r('GET', '/api/notes', expect=200)
    a.clock(now='2029-12-31T23:59:59Z')
    a.note('earlier')
    r('GET', '/api/notes', expect=200)


def api_walk(steps):
    def function(a, rng):
        r = a.req
        for _ in range(steps):
            notes = list(a.model.notes.values())
            live = [n for n in notes if not n['deleted']]
            roll = rng.random()
            if roll < 0.2 or not notes:
                a.note(' '.join(rng.sample(WORDS + UNI, rng.randint(0, 3))), random_markdown(rng, 6), rng.sample(TAGS, rng.randint(0, 3)))
            elif roll < 0.35 and live:
                n = rng.choice(live)
                r('PUT', '/api/notes/%d' % n['id'], {'title': rng.choice(WORDS), 'version': n['version'] + rng.choice([0, 0, 0, 1])})
            elif roll < 0.5 and live:
                n = rng.choice(live)
                body = {rng.choice(['pinned', 'archived']): rng.random() < 0.5}
                if rng.random() < 0.5:
                    body['version'] = n['version'] + rng.choice([0, 0, -1])
                r('PATCH', '/api/notes/%d' % n['id'], body)
            elif roll < 0.6 and live:
                r('DELETE', '/api/notes/%d' % rng.choice(live)['id'])
            elif roll < 0.7:
                r('POST', '/api/notes/%d/restore' % rng.choice(notes)['id'])
            elif roll < 0.85:
                r('GET', '/api/notes?q=%s&archived=%s' % (__import__('urllib.parse').parse.quote(search_query(rng), safe=''),
                                                           rng.choice(['0', '1', 'all'])))
            elif roll < 0.9:
                r('GET', '/api/tags?prefix=' + rng.choice(['', 'w', 'h', 'a', 'x', 'c', 't']))
            else:
                a.clock(delta=rng.choice([1, 2, 5, 9, 10, 11, 30]))
            if rng.random() < 0.02:
                a.restart(rng.choice(['term', 'kill']))
    return function


ALL.append(('api-random-walk-1', 'api', api_walk(140)))
ALL.append(('api-random-walk-2', 'api', api_walk(180)))
ALL.append(('api-random-walk-3', 'api', api_walk(220)))


# ---------------------------------------------------------------- browser scenarios


def create(u, tab, title, body='', tags='', observe=False):
    u.do('new_button', tab)
    u.do('fill', tab, label='Title', text=title)
    if body:
        u.do('fill', tab, label='Body', text=body)
    if tags:
        u.do('fill', tab, label='Tags', text=tags)
    return u.do('button', tab, within='editor', name='Save', observe=observe)


def item(name_id, name, tab=0, **kw):
    return dict(item=name_id, name=name, **kw)


@ui_case
def ui_create_edit_and_persist(u, rng):
    t = u.open()
    u.do('observe', t)
    create(u, t, 'First note', '# Heading\n\nSome *text* with `code`', 'Work, Home', observe=True)
    create(u, t, 'Second', '- a\n- b', '')
    create(u, t, '', 'untitled body', 'x')
    u.do('observe', t)
    u.do('button', t, item=1, name='Edit', observe=True)
    u.do('fill', t, label='Title', text='First note (edited)')
    u.do('fill', t, label='Body', text='[link](http://example.com/?a=1&b=2) and **bold**')
    u.do('fill', t, label='Tags', text='work')
    u.do('observe', t)
    u.do('button', t, within='editor', name='Save', observe=True)
    u.do('reload', t)
    u.do('observe', t)
    u.restart('kill')
    u.do('reload', t)
    u.do('button', t, item=2, name='Edit', observe=True)
    u.do('button', t, within='editor', name='Cancel', observe=True)
    u.do('reload', t)
    u.api('GET', '/api/notes')


@ui_case
def ui_markdown_preview_is_rendered_html(u, rng):
    t = u.open()
    u.do('new_button', t)
    for text in ['# Title\n\npara *a* **b** _c_', '- x\n- y\n\n1. one\n2. two', '```py\nif a < b: print("&")\n```',
                 '[ok](http://a.b/c?d=1&e=2) [bad](javascript:x) [rel](/p)', '<script>alert(1)</script> & "q" \'s\'',
                 'snake_case _em_ `a*b*` é\U0001f600', '', 'two\nlines', '# a\ntext\n- l\n```\nc\n```'] + \
            [random_markdown(rng, 12, cr=False) for _ in range(6)]:
        u.do('fill', t, label='Body', text=text, observe=True)
    u.do('fill', t, label='Title', text='Preview note')
    u.do('button', t, within='editor', name='Save')
    u.do('button', t, item=1, name='Edit', observe=True)


@ui_case
def ui_tag_autocomplete(u, rng):
    for tags in (['work', 'home'], ['work', 'wip'], ['work'], ['wiki', 'wip', 'wiz'], ['home']):
        u.api('POST', '/api/notes', {'title': 'n', 'tags': tags})
    t = u.open()
    u.do('new_button', t)
    for text in ['w', 'W', 'wi', 'wip', 'x', '', 'work, w', 'work, wi', 'work,w', ' h', 'work, wip, ', 'wip, wi', 'work, home']:
        u.do('fill', t, label='Tags', text=text, observe=True)
    u.do('fill', t, label='Tags', text='wi')
    u.do('option', t, name='wip', observe=True)
    u.do('fill', t, label='Tags', text='home, w')
    u.do('press', t, key='ArrowDown', observe=True)
    u.do('press', t, key='ArrowDown', observe=True)
    u.do('press', t, key='ArrowDown', observe=True)
    u.do('press', t, key='ArrowUp', observe=True)
    u.do('press', t, key='Escape', observe=True)
    u.do('fill', t, label='Tags', text='home, wi')
    u.do('press', t, key='ArrowDown')
    u.do('press', t, key='ArrowDown')
    u.do('press', t, key='Enter', observe=True)
    u.do('fill', t, label='Title', text='tagged')
    u.do('button', t, within='editor', name='Save', observe=True)
    u.do('new_button', t)
    u.do('fill', t, label='Tags', text='wi')
    u.do('press', t, key='Escape', observe=True)
    u.do('press', t, key='Escape', observe=True)


@ui_case
def ui_search_box(u, rng):
    notes = [('Alpha beta', 'gamma', ['work']), ('Straße', 'STRASSE long', ['home']), ('École', 'café', ['work', 'idea']),
             ('', 'body alpha', []), ('quoted', 'say "hi" there', ['code']), ('Beta', 'alpha beta', ['work'])]
    for title, body, tags in notes:
        u.api('POST', '/api/notes', {'title': title, 'body': body, 'tags': tags})
    t = u.open()
    u.do('observe', t)
    for q in ['alpha', 'ALPHA beta', 'alpha -beta', '"alpha beta"', '#work', '#work -#idea', 'strasse', 'STRAßE', 'CAFÉ',
              'zzz', '', '"say \\"hi\\""', '"hi"', '-alpha', '#', '"alpha', 'a', 'al', 'alp']:
        u.do('fill', t, label='Search notes', text=q, observe=True)
    u.do('fill', t, label='Search notes', text='alpha')
    u.do('archived', t, value=True, observe=True)
    u.do('archived', t, value=False, observe=True)
    u.do('button', t, item=4, name='Archive', observe=True)
    u.do('archived', t, value=True, observe=True)
    u.do('fill', t, label='Search notes', text='')
    u.do('button', t, item=4, name='Unarchive', observe=True)
    u.do('archived', t, value=False, observe=True)
    u.do('reload', t)
    u.do('observe', t)


@ui_case
def ui_pin_and_archive_buttons(u, rng):
    for i in range(5):
        u.api('POST', '/api/notes', {'title': 'note %d' % i, 'tags': ['t%d' % (i % 2)]})
        u.do('advance', 0, seconds=1) if u.sim.tabs else None
    t = u.open()
    u.do('observe', t)
    u.do('button', t, item=3, name='Pin', observe=True)
    u.do('button', t, item=1, name='Pin', observe=True)
    u.do('button', t, item=3, name='Unpin', observe=True)
    u.do('button', t, item=2, name='Archive', observe=True)
    u.do('archived', t, value=True, observe=True)
    u.do('button', t, item=2, name='Pin', observe=True)
    u.do('button', t, item=2, name='Unarchive', observe=True)
    u.do('archived', t, value=False, observe=True)
    u.do('reload', t)
    u.do('observe', t)
    u.api('GET', '/api/notes?archived=all')


@ui_case
def ui_delete_and_undo(u, rng):
    for i in range(4):
        u.api('POST', '/api/notes', {'title': 'n%d' % i, 'tags': ['t']})
    t = u.open()
    u.do('button', t, item=2, name='Delete', observe=True)
    u.do('advance', t, seconds=3)
    u.do('observe', t)
    u.do('button', t, within='toast', name='Undo', observe=True)
    u.do('button', t, item=2, name='Delete', observe=True)
    u.do('button', t, item=3, name='Delete', observe=True)
    u.do('button', t, within='toast', name='Undo', observe=True)
    u.api('GET', '/api/notes')
    u.api('POST', '/api/notes/2/restore')
    u.do('reload', t)
    u.do('observe', t)


@ui_case
def ui_toast_expires_after_ten_seconds(u, rng):
    for i in range(3):
        u.api('POST', '/api/notes', {'title': 'n%d' % i})
    t = u.open()
    u.do('button', t, item=1, name='Delete', observe=True)
    u.do('advance', t, seconds=9, observe=True)
    u.do('button', t, item=2, name='Delete', observe=True)  # replaces the toast and restarts the timer
    u.do('advance', t, seconds=9, observe=True)
    u.do('observe', t)
    u.do('advance', t, seconds=1, observe=True)
    u.api('POST', '/api/notes/2/restore')
    u.api('POST', '/api/notes/1/restore')
    u.do('button', t, item=3, name='Delete', observe=True)
    u.do('advance', t, seconds=10, observe=True)
    u.api('POST', '/api/notes/3/restore')
    u.do('reload', t)
    u.do('observe', t)


@ui_case
def ui_toast_and_server_window_agree(u, rng):
    for i in range(3):
        u.api('POST', '/api/notes', {'title': 'n%d' % i})
    t = u.open()
    u.do('button', t, item=2, name='Delete')
    u.do('advance', t, seconds=9, observe=True)
    u.do('button', t, within='toast', name='Undo', observe=True)
    u.do('button', t, item=2, name='Delete')
    u.do('advance', t, seconds=10, observe=True)
    u.api('POST', '/api/notes/2/restore')
    u.do('button', t, item=1, name='Delete')
    u.restart('term')
    u.do('observe', t)
    u.do('advance', t, seconds=2, observe=True)
    u.do('button', t, within='toast', name='Undo', observe=True)
    u.do('reload', t)
    u.do('observe', t)


@ui_case
def ui_keyboard_shortcuts(u, rng):
    for i in range(4):
        u.api('POST', '/api/notes', {'title': 'note %d' % i, 'body': 'b%d' % i, 'tags': ['t']})
    t = u.open()
    for key in ['j', 'j', 'j', 'j', 'j', 'k', 'k', 'k', 'k', 'k']:
        u.do('press', t, key=key, observe=True)
    u.do('press', t, key='p', observe=True)
    u.do('press', t, key='e', observe=True)
    u.do('fill', t, label='Title', text='edited by keys')
    u.do('press', t, key='Control+Enter', observe=True)
    u.do('press', t, key='n', observe=True)
    u.do('press', t, key='j', observe=True)  # ignored while the editor is open
    u.do('press', t, key='Escape', observe=True)
    u.do('press', t, key='/', observe=True)
    u.do('fill', t, label='Search notes', text='note')
    u.do('press', t, key='ArrowDown', observe=True)
    u.do('blur', t)
    u.do('press', t, key='j', observe=True)
    u.do('press', t, key='d', observe=True)
    u.do('press', t, key='d', observe=True)
    u.do('press', t, key='z', observe=True)
    u.do('press', t, key='n')
    u.do('fill', t, label='Title', text='made by key')
    u.do('fill', t, label='Body', text='n inside body does nothing')
    u.do('press', t, key='Control+Enter', observe=True)
    u.do('fill', t, label='Search notes', text='')
    u.do('blur', t)
    u.do('press', t, key='k', observe=True)
    u.do('press', t, key='e', observe=True)
    u.do('press', t, key='Escape', observe=True)
    u.do('archived', t, value=True)
    u.do('press', t, key='j', observe=True)  # the checkbox has focus: ignored
    u.do('press', t, key='n', observe=True)  # ignored as well: no editor opens
    u.do('archived', t, value=False)
    u.do('select', t, item=u.sim.tabs[t].items[0]['id'], observe=True)
    u.do('press', t, key='j', observe=True)  # the checkbox still has focus: ignored
    u.do('blur', t)
    u.do('press', t, key='j', observe=True)


@ui_case
def ui_conflict_reload_latest(u, rng):
    u.api('POST', '/api/notes', {'title': 'shared', 'body': 'v1 body', 'tags': ['a']})
    a, b = u.open(), u.open()
    u.do('button', a, item=1, name='Edit', observe=True)
    u.do('button', b, item=1, name='Edit', observe=True)
    u.do('fill', a, label='Title', text='title from A')
    u.do('button', a, within='editor', name='Save', observe=True)
    u.do('fill', b, label='Body', text='body from B')
    u.do('observe', b)
    u.do('button', b, within='editor', name='Save', observe=True)
    u.do('button', b, within='banner', name='Reload latest', observe=True)
    u.do('fill', b, label='Tags', text='a, b')
    u.do('button', b, within='editor', name='Save', observe=True)
    u.do('observe', a)
    u.do('reload', a)
    u.do('observe', a)


@ui_case
def ui_conflict_overwrite(u, rng):
    u.api('POST', '/api/notes', {'title': 'shared', 'body': 'v1', 'tags': []})
    a, b = u.open(), u.open()
    u.do('button', a, item=1, name='Edit')
    u.do('button', b, item=1, name='Edit')
    u.do('fill', a, label='Body', text='from A')
    u.do('button', a, within='editor', name='Save')
    u.do('fill', b, label='Body', text='from B **bold**')
    u.do('button', b, within='editor', name='Save', observe=True)
    u.api('PUT', '/api/notes/1', {'title': 'sneaky third edit', 'version': 2})
    u.do('button', b, within='banner', name='Overwrite', observe=True)
    u.do('observe', b)
    u.do('button', b, within='editor', name='Save', observe=True)
    u.do('button', b, item=1, name='Edit', observe=True)
    u.api('GET', '/api/notes/1')
    u.do('button', a, item=1, name='Edit', observe=True)
    u.api('PUT', '/api/notes/1', {'title': 'bumped', 'version': u.model.notes[1]['version']})
    u.do('button', a, within='editor', name='Save', observe=True)
    u.do('button', a, within='banner', name='Overwrite', observe=True)
    u.api('GET', '/api/notes/1')


@ui_case
def ui_stale_tab_actions(u, rng):
    for i in range(4):
        u.api('POST', '/api/notes', {'title': 'n%d' % i})
    a, b = u.open(), u.open()
    u.do('button', a, item=1, name='Pin', observe=True)
    u.do('button', a, item=1, name='Unpin', observe=True)
    u.do('button', b, item=1, name='Pin', observe=True)  # b is stale: refused, the list is refreshed and the note stays unpinned
    u.do('observe', b)
    u.do('button', b, item=1, name='Pin', observe=True)  # stale version: the list is refreshed instead
    u.do('button', b, item=1, name='Unpin', observe=True)
    u.do('button', a, item=2, name='Delete', observe=True)
    u.do('button', b, item=2, name='Pin', observe=True)  # the note is gone: refresh
    u.do('button', a, item=3, name='Delete', observe=True)
    u.do('button', b, item=3, name='Edit', observe=True)
    u.do('button', a, item=4, name='Edit', observe=True)
    u.do('button', b, item=4, name='Delete', observe=True)
    u.do('fill', a, label='Title', text='gone')
    u.do('button', a, within='editor', name='Save', observe=True)
    u.do('observe', a)
    u.do('button', a, within='toast', name='Undo', observe=True)
    u.do('observe', b)


@ui_case
def ui_form_errors_and_cancel(u, rng):
    t = u.open()
    u.do('new_button', t)
    u.do('fill', t, label='Title', text='x' * 101)
    u.do('fill', t, label='Tags', text='ok, bad tag!, Another')
    u.do('button', t, within='editor', name='Save', observe=True)
    u.do('fill', t, label='Title', text='fine')
    u.do('button', t, within='editor', name='Save', observe=True)
    u.do('fill', t, label='Tags', text='ok, fine')
    u.do('button', t, within='editor', name='Save', observe=True)
    u.do('new_button', t)
    u.do('fill', t, label='Title', text='discarded')
    u.do('button', t, within='editor', name='Cancel', observe=True)
    u.do('new_button', t)
    u.do('fill', t, label='Title', text='first draft')
    u.do('new_button', t, observe=True)  # opening the editor again discards the draft
    u.do('button', t, item=1, name='Edit', observe=True)
    u.do('button', t, item=1, name='Delete', observe=True)  # deleting the open note closes the editor
    u.do('new_button', t)
    u.do('fill', t, label='Title', text='t' * 100)
    u.do('fill', t, label='Body', text='b' * 300)
    u.do('button', t, within='editor', name='Save', observe=True)


@ui_case
def ui_restart_keeps_everything(u, rng):
    t = u.open()
    create(u, t, 'Persist me', 'body *one*', 'keep')
    create(u, t, 'Delete me', '', '')
    u.do('button', t, item=2, name='Pin')
    u.do('button', t, item=1, name='Archive')
    u.do('button', t, item=2, name='Delete', observe=True)
    u.restart('kill')
    u.do('observe', t)
    u.do('button', t, within='toast', name='Undo', observe=True)
    u.restart('term')
    u.do('reload', t)
    u.do('observe', t)
    u.do('archived', t, value=True, observe=True)
    create(u, t, 'After restart', '', 'keep')
    u.api('GET', '/api/notes?archived=all')


def ui_walk(steps, restarts=False):
    def function(u, rng):
        words = WORDS + UNI + ['alpha', '#hash', '-x']
        t0 = u.open()
        for i in range(rng.randint(2, 5)):
            u.api('POST', '/api/notes', {'title': ' '.join(rng.sample(words, rng.randint(0, 2))), 'body': random_markdown(rng, 5, cr=False),
                                         'tags': rng.sample(TAGS[:6], rng.randint(0, 3))})
        u.do('reload', t0)
        for _ in range(steps):
            tabs = u.sim.tabs
            t = rng.choice([0, 0, 0, len(tabs) - 1]) if tabs else 0
            tab = tabs[t]
            notes = tab.items
            editor = tab.editor
            choices = ['new', 'key', 'search', 'archived', 'select', 'item', 'advance', 'api', 'reload']
            weights = [3, 8, 3, 1, 2, 8, 3, 3, 1]
            if editor is not None:
                choices += ['title', 'body', 'tags', 'save', 'cancel']
                weights += [3, 4, 5, 5, 1]
                if editor['banner']:
                    choices += ['reload_latest', 'overwrite']
                    weights += [4, 4]
                if editor['suggestions']:
                    choices += ['option']
                    weights += [3]
            if tab.toast:
                choices += ['undo']
                weights += [4]
            if len(tabs) < 2:
                choices += ['open']
                weights += [3]
            what = rng.choices(choices, weights)[0]
            if what == 'open':
                u.open()
            elif what == 'new':
                u.do('new_button', t)
            elif what == 'key':
                typing = tab.focus in ('Title', 'Body', 'Tags', 'Search notes')  # printable keys would be typed
                keys = (['Control+Enter'] if tab.focus == 'Search notes' else ['Escape', 'Control+Enter']) if typing else ['n', 'j', 'k', 'e', 'p', 'd', '/', 'Escape', 'Control+Enter', 'z']
                if editor is not None and tab.focus == 'Tags' and editor['suggestions']:
                    keys += ['ArrowDown', 'ArrowUp', 'Enter']
                key = rng.choice(keys)
                if key == 'Enter' and editor['active'] < 0:
                    key = 'ArrowDown'
                u.do('press', t, key=key, observe=rng.random() < 0.3)
            elif what == 'search':
                text = rng.choice(['', 'alpha', search_query(rng), rng.choice(words)])
                if text != tab.query:
                    u.do('fill', t, label='Search notes', text=text)
            elif what == 'archived':
                u.do('archived', t, value=not tab.archived)
            elif what == 'select' and notes:
                u.do('select', t, item=rng.choice(notes)['id'])
            elif what == 'item' and notes:
                n = rng.choice(notes)
                name = rng.choice(['Pin' if not n['pinned'] else 'Unpin', 'Archive' if not n['archived'] else 'Unarchive', 'Edit', 'Delete'])
                u.do('button', t, item=n['id'], name=name, observe=rng.random() < 0.3)
            elif what == 'advance':
                u.do('advance', t, seconds=rng.choice([1, 2, 5, 9, 10, 11]))
            elif what == 'api':
                if u.model.notes and rng.random() < 0.7:
                    n = rng.choice(list(u.model.notes.values()))
                    u.api(*rng.choice([('PUT', '/api/notes/%d' % n['id'], {'title': rng.choice(words), 'version': n['version']}),
                                       ('PATCH', '/api/notes/%d' % n['id'], {'pinned': rng.random() < 0.5}),
                                       ('DELETE', '/api/notes/%d' % n['id']),
                                       ('POST', '/api/notes/%d/restore' % n['id'])]))
                else:
                    u.api('POST', '/api/notes', {'title': rng.choice(words), 'tags': rng.sample(TAGS[:6], rng.randint(0, 2))})
            elif what == 'reload':
                u.do('reload', t)
            elif what in ('title', 'body', 'tags'):
                label = what.capitalize()
                text = {'title': lambda: rng.choice(words) + rng.choice(['', ' x' * rng.randint(0, 3)]),
                        'body': lambda: random_markdown(rng, 8, cr=False),
                        'tags': lambda: rng.choice(['', 'a', 'w', ', '.join(rng.sample(TAGS, 2)), rng.choice(TAGS) + ', ' + rng.choice(TAGS[:3]),
                                                    'bad tag', rng.choice(TAGS[:4]) + ', '])}[what]()
                if text != editor[what]:
                    u.do('fill', t, label=label, text=text)
            elif what == 'save':
                u.do('button', t, within='editor', name='Save', observe=rng.random() < 0.5)
            elif what == 'cancel':
                u.do('button', t, within='editor', name='Cancel')
            elif what == 'reload_latest':
                u.do('button', t, within='banner', name='Reload latest')
            elif what == 'overwrite':
                u.do('button', t, within='banner', name='Overwrite')
            elif what == 'option':
                u.do('option', t, name=rng.choice(editor['suggestions']))
            elif what == 'undo':
                u.do('button', t, within='toast', name='Undo')
            if restarts and rng.random() < 0.04:
                u.restart(rng.choice(['term', 'kill']))
            if rng.random() < 0.25:
                u.do('observe', rng.randrange(len(u.sim.tabs)))
        for index in range(len(u.sim.tabs)):
            u.do('observe', index)
    return function


ALL.append(('ui-random-walk-1', 'ui', ui_walk(45)))
ALL.append(('ui-random-walk-2', 'ui', ui_walk(55, True)))
ALL.append(('ui-random-walk-3', 'ui', ui_walk(45, True)))
