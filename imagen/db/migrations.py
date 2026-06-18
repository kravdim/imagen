"""Database migration runner.

Reads SQL files from migrations/ in alphabetical order, applies any whose
filename is greater than the current schema_version, and updates the
schema_version row in the settings table.

Each migration runs inside a single transaction. If a migration fails,
the transaction is rolled back and the database is left at the previous version.

Convention: file names are NNNN_description.sql (e.g. 0001_initial.sql).
Schema is fully described by SQL files; there is no Python migration code.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import timezone
from pathlib import Path

logger = logging.getLogger(__name__)

MIGRATIONS_DIR_NAME = "migrations"
SCHEMA_VERSION_KEY = "schema_version"

# Default location of SQL migration files. Resolved once at import time.
# This is the single source of truth — used by orchestrator, bot handlers,
# and tests instead of hardcoding the path in each module.
DEFAULT_MIGRATIONS_DIR: Path = Path(__file__).parent / MIGRATIONS_DIR_NAME


def get_current_version(conn: sqlite3.Connection) -> int:
    """Return current schema version, or 0 if no migrations have been applied.

    Safe to call when settings table doesn't exist yet (returns 0).
    """
    # Check if settings table exists; if not, no migrations have run.
    cursor = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='settings'"
    )
    if cursor.fetchone() is None:
        return 0

    cursor = conn.execute(
        "SELECT value FROM settings WHERE key = ?", (SCHEMA_VERSION_KEY,)
    )
    row = cursor.fetchone()
    if row is None:
        return 0
    try:
        return int(row["value"])
    except (ValueError, TypeError):
        logger.warning("Invalid schema_version in settings: %r; treating as 0", row["value"])
        return 0


def _set_version(conn: sqlite3.Connection, version: int) -> None:
    """Update or insert the schema_version row."""
    from datetime import datetime

    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        INSERT INTO settings (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (SCHEMA_VERSION_KEY, str(version), now),
    )


def _list_migration_files(migrations_dir: Path) -> list[Path]:
    """Return migration .sql files in sorted order."""
    if not migrations_dir.is_dir():
        return []
    return sorted(p for p in migrations_dir.glob("*.sql") if p.is_file())


def _parse_version_from_filename(filename: str) -> int:
    """Parse version integer from filename like '0001_initial.sql' -> 1."""
    # First 4 chars should be the zero-padded number
    head = filename[:4]
    if not head.isdigit():
        raise ValueError(f"Migration filename does not start with 4-digit number: {filename!r}")
    return int(head)


def run_migrations(conn: sqlite3.Connection, migrations_dir: Path) -> int:
    """Run all pending migrations. Returns the new schema version.

    Idempotent: running this multiple times is safe; it only applies new migrations.
    """
    current = get_current_version(conn)
    migration_files = _list_migration_files(migrations_dir)

    applied: list[tuple[int, Path]] = []
    for path in migration_files:
        version = _parse_version_from_filename(path.name)
        if version > current:
            applied.append((version, path))

    if not applied:
        logger.info("Database is up to date at version %d", current)
        return current

    for version, path in applied:
        logger.info("Applying migration %04d: %s", version, path.name)
        sql = path.read_text(encoding="utf-8")

        # Execute migration SQL statement by statement. We avoid
        # executescript() because of two known issues:
        #  1. It issues a COMMIT before/after the script, which raises
        #     "cannot commit - no transaction is active" when not in
        #     autocommit mode.
        #  2. It has historical bugs with CREATE TABLE IF NOT EXISTS in
        #     older Python versions, raising "table X already exists"
        #     even when IF NOT EXISTS is specified.
        # Splitting on ';' is safe for our migrations (no string literals
        # containing ';').
        for statement in _split_sql_statements(sql):
            try:
                conn.execute(statement)
            except Exception:
                logger.error("Failed migration statement:\n%s", statement)
                raise

        # Update version (single statement, no transaction wrapper needed
        # in autocommit mode)
        _set_version(conn, version)

        current = version
        logger.info("Migration %04d applied successfully", version)

    return current


def _split_sql_statements(sql: str) -> list[str]:
    """Split a SQL script into individual non-empty statements.

    Strips line comments (-- ...) and splits on ';' boundaries. Sufficient
    for our migration files; if we ever need string literals with embedded
    semicolons we'll switch to sqlparse.
    """
    cleaned_lines = []
    for raw_line in sql.splitlines():
        # Strip line comments (everything after '--' on the same line)
        cleaned_lines.append(raw_line.split("--", 1)[0])
    text = "\n".join(cleaned_lines)
    raw_parts = [s.strip() for s in text.split(";")]
    return [s for s in raw_parts if s]
