"""SQLite database connection management.

We use a single connection per process (SQLite is fine with this for our workload)
with WAL mode for better concurrency, foreign keys ON, and a 5s busy timeout.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path


def _configure_connection(conn: sqlite3.Connection) -> None:
    """Apply project-wide connection settings."""
    # WAL mode: better concurrency (readers don't block writers)
    conn.execute("PRAGMA journal_mode = WAL")
    # NORMAL is safe with WAL for our workload (no crash recovery needed for power loss)
    conn.execute("PRAGMA synchronous = NORMAL")
    # Enforce foreign keys
    conn.execute("PRAGMA foreign_keys = ON")
    # Wait up to 5s if DB is locked (e.g. concurrent migration)
    conn.execute("PRAGMA busy_timeout = 5000")
    # Return rows as dicts (sqlite3.Row supports both index and column access)
    conn.row_factory = sqlite3.Row


def open_connection(db_path: Path) -> sqlite3.Connection:
    """Open a new SQLite connection with project settings applied.

    Caller is responsible for closing the connection.
    """
    conn = sqlite3.connect(
        str(db_path),
        isolation_level=None,  # autocommit mode; we use explicit BEGIN/COMMIT
        timeout=5.0,
    )
    _configure_connection(conn)
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Generator[sqlite3.Connection, None, None]:
    """Context manager for explicit transactions.

    Usage:
        with transaction(conn) as c:
            c.execute(...)
            c.execute(...)
        # Commits on success, rolls back on exception
    """
    conn.execute("BEGIN")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
