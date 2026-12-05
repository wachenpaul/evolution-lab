"""Value semantics: NULL is None, INTEGER is int, REAL is float, TEXT is str."""
from __future__ import annotations


def is_number(value) -> bool:
    return type(value) in (int, float)


def type_name(value) -> str:
    if type(value) is int:
        return 'INTEGER'
    if type(value) is float:
        return 'REAL'
    return 'TEXT'


def to_number(value):
    """Numeric value of a TEXT operand (leading numeric prefix, as SQLite does); 0 if none."""
    if is_number(value):
        return value
    text = value.strip()
    end = 0
    while end < len(text) and (text[end].isdigit() or (end == 0 and text[end] in '+-') or text[end] == '.'):
        end += 1
    try:
        number = float(text[:end])
    except ValueError:
        return 0
    return int(number) if number.is_integer() and '.' not in text[:end] else number


def truth(value):
    """True, False or None (unknown)."""
    if value is None:
        return None
    return to_number(value) != 0


def from_truth(flag):
    return None if flag is None else int(flag)


def arithmetic(op: str, left, right):
    if left is None or right is None:
        return None
    left, right = to_number(left), to_number(right)
    if op == '+':
        result = left + right
    elif op == '-':
        result = left - right
    elif op == '*':
        result = left * right
    elif op == '/':
        if right == 0:
            return None
        if type(left) is int and type(right) is int:
            quotient = abs(left) // abs(right)
            return quotient if (left >= 0) == (right >= 0) else -quotient
        return float(left) / float(right)
    elif op == '%':
        both_int = type(left) is int and type(right) is int
        left_i, right_i = int(left), int(right)
        if right_i == 0:
            return None
        remainder = abs(left_i) % abs(right_i)
        remainder = remainder if left_i >= 0 else -remainder
        return remainder if both_int else float(remainder)
    else:
        raise AssertionError(op)
    if type(left) is float or type(right) is float:
        return float(result)
    return result


def concat(left, right):
    if left is None or right is None:
        return None
    return to_text(left) + to_text(right)


def to_text(value) -> str:
    if type(value) is float:
        text = f'{value:.15g}'
        if 'e' not in text and '.' not in text and 'inf' not in text and 'nan' not in text:
            text += '.0'
        return text
    return str(value)


def compare(left, right) -> int:
    """Total order used for sorting, MIN/MAX and comparisons: NULL < numbers < text."""
    left_rank = 0 if left is None else (1 if is_number(left) else 2)
    right_rank = 0 if right is None else (1 if is_number(right) else 2)
    if left_rank != right_rank:
        return -1 if left_rank < right_rank else 1
    if left_rank == 0 or left == right:
        return 0
    return -1 if left < right else 1


def comparison(op: str, left, right):
    if left is None or right is None:
        return None
    order = compare(left, right)
    return int({'=': order == 0, '!=': order != 0, '<': order < 0, '<=': order <= 0,
                '>': order > 0, '>=': order >= 0}[op])


def sort_key(value):
    if value is None:
        return (3, 0)
    if is_number(value):
        return (1, value)
    return (2, value)


def ascii_lower(text: str) -> str:
    return ''.join(chr(ord(c) + 32) if 'A' <= c <= 'Z' else c for c in text)


def ascii_upper(text: str) -> str:
    return ''.join(chr(ord(c) - 32) if 'a' <= c <= 'z' else c for c in text)


def like(value, pattern) -> bool:
    """SQL LIKE: % any sequence, _ one character, ASCII letters compared case-insensitively."""
    text, pat = ascii_lower(to_text(value)), ascii_lower(to_text(pattern))
    # dynamic programming over pattern positions
    states = {0}
    for ch in text:
        states = _close(states, pat)
        following = set()
        for state in states:
            if state < len(pat):
                if pat[state] == '%':
                    following.add(state)
                elif pat[state] == '_' or pat[state] == ch:
                    following.add(state + 1)
        states = following
        if not states:
            return False
    return len(pat) in _close(states, pat)


def _close(states, pat):
    result = set(states)
    stack = list(states)
    while stack:
        state = stack.pop()
        if state < len(pat) and pat[state] == '%' and state + 1 not in result:
            result.add(state + 1)
            stack.append(state + 1)
    return result
