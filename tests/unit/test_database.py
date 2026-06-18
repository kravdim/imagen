"""Tests for database connection management."""

from __future__ import annotations

from pathlib import Path

import pytest

from imagen.db.database import open_connection, transaction


def test_open_connection_creates_file(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    assert not db_path.exists()
    conn = open_connection(db_path)
    try:
        assert db_path.exists()
    finally:
        conn.close()


def test_connection_settings_applied(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    conn = open_connection(db_path)
    try:
        # Check journal mode is WAL
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode.lower() == "wal"

        # Check foreign keys are ON
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert fk == 1

        # Check row factory returns Row objects (supports dict-like access)
        conn.execute("CREATE TABLE t (x INTEGER)")
        conn.execute("INSERT INTO t VALUES (42)")
        row = conn.execute("SELECT * FROM t").fetchone()
        assert row["x"] == 42
    finally:
        conn.close()


def test_transaction_commits(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    conn = open_connection(db_path)
    try:
        conn.execute("CREATE TABLE t (x INTEGER)")

        with transaction(conn):
            conn.execute("INSERT INTO t VALUES (1)")
            conn.execute("INSERT INTO t VALUES (2)")

        n = conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]
        assert n == 2
    finally:
        conn.close()


def test_transaction_rolls_back_on_exception(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    conn = open_connection(db_path)
    try:
        conn.execute("CREATE TABLE t (x INTEGER)")
        conn.execute("INSERT INTO t VALUES (1)")

        with pytest.raises(RuntimeError, match="boom"):
            with transaction(conn):
                conn.execute("INSERT INTO t VALUES (2)")
                raise RuntimeError("boom")

        # First insert persists, second rolled back
        rows = conn.execute("SELECT * FROM t").fetchall()
        assert len(rows) == 1
        assert rows[0][0] == 1
    finally:
        conn.close()


def test_concurrent_readers_dont_block_with_wal(tmp_path: Path) -> None:
    """WAL mode allows readers and writers to coexist."""
    db_path = tmp_path / "test.db"
    writer = open_connection(db_path)
    reader = open_connection(db_path)
    try:
        writer.execute("CREATE TABLE t (x INTEGER)")
        writer.execute("INSERT INTO t VALUES (1)")

        # Reader can read while writer has open transaction
        writer.execute("BEGIN")
        writer.execute("INSERT INTO t VALUES (2)")

        rows = reader.execute("SELECT * FROM t").fetchall()
        # Reader sees committed state (1 row)
        assert len(rows) == 1

        writer.execute("COMMIT")
        # After commit, reader can see new data on next query
        rows = reader.execute("SELECT * FROM t").fetchall()
        assert len(rows) == 2
    finally:
        writer.close()
        reader.close()
