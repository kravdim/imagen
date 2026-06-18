"""Tests for migration runner."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from imagen.db.database import open_connection
from imagen.db.migrations import DEFAULT_MIGRATIONS_DIR, get_current_version, run_migrations


def test_default_migrations_dir_exists() -> None:
    """DEFAULT_MIGRATIONS_DIR must point to the real db/migrations dir.

    Regression for Bug 1.1: handlers/__init__.py had `_MIGRATIONS_DIR` pointing
    to a non-existent path (extra "imagen" segment), so migrations from the bot
    handlers were never applied.
    """
    assert DEFAULT_MIGRATIONS_DIR.is_dir(), (
        f"DEFAULT_MIGRATIONS_DIR does not exist or is not a dir: {DEFAULT_MIGRATIONS_DIR}"
    )
    initial = DEFAULT_MIGRATIONS_DIR / "0001_initial.sql"
    assert initial.is_file(), f"Missing 0001_initial.sql in {DEFAULT_MIGRATIONS_DIR}"


def test_default_migrations_dir_resolves_to_project_migrations(tmp_path: Path) -> None:
    """The constant must point to db/migrations inside the project, not
    somewhere arbitrary. We verify by applying migrations from that path to a
    fresh DB and checking the schema matches db/models.py expectations."""
    db_path = tmp_path / "test.db"
    conn = open_connection(db_path)
    try:
        new_version = run_migrations(conn, DEFAULT_MIGRATIONS_DIR)
        assert new_version >= 1
        # 'users' and 'generations' tables should be present
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        names = {r[0] for r in rows}
        assert "users" in names
        assert "generations" in names
    finally:
        conn.close()


def test_get_current_version_no_settings(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    conn = open_connection(db_path)
    try:
        assert get_current_version(conn) == 0
    finally:
        conn.close()


def test_get_current_version_no_table(tmp_path: Path) -> None:
    """When settings table doesn't exist, version is 0."""
    db_path = tmp_path / "test.db"
    conn = open_connection(db_path)
    try:
        # No tables at all
        assert get_current_version(conn) == 0
    finally:
        conn.close()


def test_run_initial_migration(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "0001_initial.sql").write_text(
        """
        CREATE TABLE users (id INTEGER PRIMARY KEY);
        CREATE TABLE settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """,
        encoding="utf-8",
    )

    db_path = tmp_path / "test.db"
    conn = open_connection(db_path)
    try:
        new_version = run_migrations(conn, migrations)
        assert new_version == 1
        assert get_current_version(conn) == 1

        # Verify tables exist
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
        table_names = {r[0] for r in tables}
        assert "users" in table_names
        assert "settings" in table_names
    finally:
        conn.close()


def test_run_migrations_idempotent(tmp_path: Path) -> None:
    """Running migrations twice doesn't re-apply them."""
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "0001_initial.sql").write_text(
        "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);\n"
        "CREATE TABLE t (x INTEGER);",
        encoding="utf-8",
    )

    db_path = tmp_path / "test.db"
    conn = open_connection(db_path)
    try:
        run_migrations(conn, migrations)
        first_version = get_current_version(conn)

        # Run again
        run_migrations(conn, migrations)
        second_version = get_current_version(conn)

        assert first_version == second_version == 1
    finally:
        conn.close()


def test_run_multiple_migrations(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "0001_initial.sql").write_text(
        "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);\n"
        "CREATE TABLE t1 (x INTEGER);",
        encoding="utf-8",
    )
    (migrations / "0002_add_column.sql").write_text(
        "ALTER TABLE t1 ADD COLUMN y TEXT;",
        encoding="utf-8",
    )
    (migrations / "0003_create_t2.sql").write_text(
        "CREATE TABLE t2 (z INTEGER);",
        encoding="utf-8",
    )

    db_path = tmp_path / "test.db"
    conn = open_connection(db_path)
    try:
        new_version = run_migrations(conn, migrations)
        assert new_version == 3
        assert get_current_version(conn) == 3
    finally:
        conn.close()


def test_run_migrations_partial(tmp_path: Path) -> None:
    """If only some migrations are new, only those run."""
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "0001_initial.sql").write_text(
        "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);\n"
        "CREATE TABLE t1 (x INTEGER);",
        encoding="utf-8",
    )
    (migrations / "0002_add_column.sql").write_text(
        "ALTER TABLE t1 ADD COLUMN y TEXT;",
        encoding="utf-8",
    )

    db_path = tmp_path / "test.db"
    conn = open_connection(db_path)
    try:
        # Apply first migration
        run_migrations(conn, migrations)
        assert get_current_version(conn) == 2

        # Add a third migration and re-run; only new one should apply
        (migrations / "0003_create_t2.sql").write_text(
            "CREATE TABLE t2 (z INTEGER);",
            encoding="utf-8",
        )
        new_version = run_migrations(conn, migrations)
        assert new_version == 3
    finally:
        conn.close()


def test_run_migrations_failed_rolls_back(tmp_path: Path) -> None:
    """A failed migration does not advance the schema version.

    Note: SQLite in autocommit mode commits each DDL statement individually,
    so we can't fully roll back a partially-applied migration. Our contract
    is simpler: if a migration fails, schema_version stays at the previous
    value, signaling that the migration must be fixed and re-run.
    """
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "0001_initial.sql").write_text(
        "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);\n"
        "CREATE TABLE t1 (x INTEGER);",
        encoding="utf-8",
    )

    db_path = tmp_path / "test.db"
    conn = open_connection(db_path)
    try:
        # First call: only 0001 exists, should succeed
        run_migrations(conn, migrations)
        assert get_current_version(conn) == 1

        # Now add a bad migration and re-run
        (migrations / "0002_bad.sql").write_text(
            "INVALID SQL HERE;",
            encoding="utf-8",
        )

        with pytest.raises(sqlite3.OperationalError):
            run_migrations(conn, migrations)

        # Version remains at 1; the bad migration didn't advance it
        assert get_current_version(conn) == 1
    finally:
        conn.close()


def test_filename_parse_error(tmp_path: Path) -> None:
    """Files not matching NNNN_*.sql pattern raise an error during run."""
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "notnumbered.sql").write_text(
        "CREATE TABLE t (x INTEGER);",
        encoding="utf-8",
    )

    db_path = tmp_path / "test.db"
    conn = open_connection(db_path)
    try:
        with pytest.raises(ValueError, match="4-digit number"):
            run_migrations(conn, migrations)
    finally:
        conn.close()
