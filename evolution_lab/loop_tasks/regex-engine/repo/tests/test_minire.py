import os
import subprocess
import sys

import pytest

import minire

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_literal_search_span():
    assert minire.search('b', 'abc').span() == (1, 2)
    assert minire.search('x', 'abc') is None


def test_groups_and_spans():
    match = minire.match(r'(\w+)@(\w+)\.com', 'joe@example.com')
    assert match.groups() == ('joe', 'example')
    assert match.span(2) == (4, 11)
    assert match.group(0, 1) == ('joe@example.com', 'joe')


def test_class_and_quantifier():
    assert minire.findall(r'[0-9]+', 'a1b22c333') == ['1', '22', '333']


def test_lazy_quantifier():
    assert minire.match(r'<.+?>', '<a><b>').group() == '<a>'


def test_backreference():
    assert minire.search(r'(\w)\1', 'abccd').group() == 'cc'


def test_group_without_value():
    match = minire.match(r'(a)|(b)', 'b')
    assert match.groups() == (None, 'b')
    assert match.span(1) == (-1, -1)
    assert match.groups('-') == ('-', 'b')


def test_sub_with_template():
    assert minire.sub(r'(\w+) (\w+)', r'\2 \1', 'hello world') == 'world hello'
    assert minire.compile(r'o').subn('0', 'foo boo', count=3) == ('f00 b0o', 3)


def test_split():
    assert minire.split(r',\s*', 'a, b,c') == ['a', 'b', 'c']


@pytest.mark.parametrize('pattern', ['a**', '(a', '[z-a]', r'\q'])
def test_invalid_patterns_raise(pattern):
    with pytest.raises(minire.error):
        minire.compile(pattern)


def test_flags():
    assert minire.search('ABC', 'xabc', minire.I).span() == (1, 4)
    assert minire.findall(r'^\w', 'a\nb', minire.M) == ['a', 'b']


def test_runs_without_re_module():
    result = subprocess.run([sys.executable, os.path.join(ROOT, 'scripts', 'run_isolated.py')],
                            capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0, result.stdout + result.stderr
