"""SQLite connection, transactions. Tables are in each repository.py."""

import sqlite3
from contextlib import contextmanager


def connect(path):
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 10000")
    con.execute("PRAGMA synchronous = NORMAL")
    return con


@contextmanager
def write_tx(con):
    """Take SQLite's single write lock up front, so that every check inside
    the block still holds when the block writes."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")
