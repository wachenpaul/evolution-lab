"""A small spreadsheet engine."""
from .engine import Sheet
from .values import CellError

__all__ = ['Sheet', 'CellError']
