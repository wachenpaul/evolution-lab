import os
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL,
  salt TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tokens (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS boards (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
  owner_id INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS members (board_id INTEGER NOT NULL, user_id INTEGER NOT NULL, role TEXT NOT NULL,
  PRIMARY KEY (board_id, user_id));
CREATE TABLE IF NOT EXISTS columns (id INTEGER PRIMARY KEY AUTOINCREMENT, board_id INTEGER NOT NULL,
  name TEXT NOT NULL, wip_limit INTEGER, position INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS cards (id INTEGER PRIMARY KEY AUTOINCREMENT, board_id INTEGER NOT NULL,
  column_id INTEGER NOT NULL, position INTEGER NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL,
  labels TEXT NOT NULL, assignee_id INTEGER, due_date TEXT, created_by INTEGER NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS activity (id INTEGER PRIMARY KEY AUTOINCREMENT, board_id INTEGER NOT NULL,
  at TEXT NOT NULL, actor_id INTEGER NOT NULL, action TEXT NOT NULL, card_id INTEGER, details TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS cards_board ON cards (board_id);
CREATE INDEX IF NOT EXISTS activity_board ON activity (board_id);
"""


class Database:
    def __init__(self, data_dir):
        os.makedirs(data_dir, exist_ok=True)
        self.connection = sqlite3.connect(os.path.join(data_dir, 'kanban.sqlite3'), check_same_thread=False,
                                          isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute('PRAGMA synchronous=FULL')
        self.connection.execute('PRAGMA foreign_keys=OFF')
        self.connection.executescript(SCHEMA)
        self.connection.execute('DELETE FROM tokens')
        self.lock = threading.RLock()

    def one(self, sql, *args):
        return self.connection.execute(sql, args).fetchone()

    def all(self, sql, *args):
        return self.connection.execute(sql, args).fetchall()

    def run(self, sql, *args):
        return self.connection.execute(sql, args)
