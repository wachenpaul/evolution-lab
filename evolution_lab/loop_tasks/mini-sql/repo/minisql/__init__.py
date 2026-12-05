"""minisql: a small in-memory SQL engine."""
from .database import Database
from .errors import SQLError

__all__ = ['Database', 'SQLError']
