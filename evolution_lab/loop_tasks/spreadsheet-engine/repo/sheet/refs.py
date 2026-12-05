"""Cell addresses: columns A..ZZ (1..702), rows 1..10000."""
from __future__ import annotations

MAX_ROW = 10000
MAX_COL = 702


def col_to_index(letters: str) -> int:
    """'A' -> 1, 'Z' -> 26, 'AA' -> 27 (case-insensitive)."""
    index = 0
    for ch in letters.upper():
        if not 'A' <= ch <= 'Z':
            raise ValueError(f'bad column {letters!r}')
        index = index * 26 + (ord(ch) - 64)
    return index


def index_to_col(index: int) -> str:
    letters = ''
    while index > 0:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def parse_address(text: str) -> tuple[int, int]:
    """'B3' -> (3, 2) as (row, col). Raises ValueError for anything else."""
    i = 0
    while i < len(text) and text[i].isascii() and text[i].isalpha():
        i += 1
    letters, digits = text[:i], text[i:]
    if not 1 <= len(letters) <= 2 or not digits.isascii() or not digits.isdigit() or digits.startswith('0'):
        raise ValueError(f'bad address {text!r}')
    row, col = int(digits), col_to_index(letters)
    if not (1 <= row <= MAX_ROW and 1 <= col <= MAX_COL):
        raise ValueError(f'address out of range {text!r}')
    return row, col


def format_address(row: int, col: int) -> str:
    return f'{index_to_col(col)}{row}'
