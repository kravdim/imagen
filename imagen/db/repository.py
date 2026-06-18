"""Repository layer for database access.

Repositories wrap raw SQL in domain-aware methods, returning typed dataclasses.
They accept a sqlite3.Connection (with row_factory=sqlite3.Row) and never own
the connection lifecycle. Use with db.transaction(conn) for multi-statement
write operations.

Conventions:
- All methods take `conn` as first arg.
- `create_*` returns the new entity (with id populated for autoincrement).
- `get_*` returns the entity or None.
- `list_*` returns a list (empty list, never None).
- `update_*` returns bool indicating whether the row was found and updated.
- `delete_*` returns bool.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import timezone, datetime
from typing import Any, Literal

# ============================================================================
# Domain types
# ============================================================================

# Generation modes
Mode = Literal["verbatim", "polished"]

# Generation status (matches what's stored in DB)
Status = Literal[
    "pending", "submitting", "in_progress", "completed", "failed", "timeout", "cancelled"
]


def _utcnow() -> str:
    """ISO 8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class User:
    """Telegram user."""

    id: int  # Telegram user_id
    username: str | None
    first_name: str | None
    nsfw_enabled: bool
    locale: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class Generation:
    """A single image generation request and its outcome."""

    id: int
    user_id: int
    comfyui_prompt_id: str | None
    mode: str  # 'verbatim' | 'polished'
    raw_prompt: str
    final_prompt: str
    negative_prompt: str | None
    model: str  # 'flux1' | 'flux2' | 'sdxl'
    width: int
    height: int
    steps: int
    cfg_scale: float
    seed: int | None
    status: str
    error_message: str | None
    image_filename: str | None
    image_size_bytes: int | None
    generation_time_ms: int | None
    created_at: str
    completed_at: str | None

    @property
    def is_terminal(self) -> bool:
        """Whether the generation is in a final state (no more updates expected)."""
        return self.status in ("completed", "failed", "timeout", "cancelled")


# ============================================================================
# Row → dataclass converters
# ============================================================================


def _row_to_user(row: sqlite3.Row) -> User:
    return User(
        id=row["id"],
        username=row["username"],
        first_name=row["first_name"],
        nsfw_enabled=bool(row["nsfw_enabled"]),
        locale=row["locale"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_generation(row: sqlite3.Row) -> Generation:
    return Generation(
        id=row["id"],
        user_id=row["user_id"],
        comfyui_prompt_id=row["comfyui_prompt_id"],
        mode=row["mode"],
        raw_prompt=row["raw_prompt"],
        final_prompt=row["final_prompt"],
        negative_prompt=row["negative_prompt"],
        model=row["model"],
        width=row["width"],
        height=row["height"],
        steps=row["steps"],
        cfg_scale=row["cfg_scale"],
        seed=row["seed"],
        status=row["status"],
        error_message=row["error_message"],
        image_filename=row["image_filename"],
        image_size_bytes=row["image_size_bytes"],
        generation_time_ms=row["generation_time_ms"],
        created_at=row["created_at"],
        completed_at=row["completed_at"],
    )


# ============================================================================
# UsersRepository
# ============================================================================


class UsersRepository:
    """CRUD for users table."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def upsert(
        self,
        user_id: int,
        username: str | None,
        first_name: str | None,
        locale: str | None = None,
    ) -> User:
        """Create or update a user. Preserves nsfw_enabled on update.

        If the user is new, nsfw_enabled defaults to False.
        """
        now = _utcnow()
        # Try to insert; on conflict, update mutable fields
        self._conn.execute(
            """
            INSERT INTO users (id, username, first_name, nsfw_enabled, locale, created_at, updated_at)
            VALUES (?, ?, ?, 0, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name,
                locale = COALESCE(excluded.locale, users.locale),
                updated_at = excluded.updated_at
            """,
            (user_id, username, first_name, locale, now, now),
        )
        user = self.get(user_id)
        assert user is not None, "User just upserted should exist"
        return user

    def get(self, user_id: int) -> User | None:
        cursor = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        return _row_to_user(row) if row else None

    def set_nsfw_enabled(self, user_id: int, enabled: bool) -> bool:
        """Toggle NSFW opt-in. Returns True if user exists."""
        now = _utcnow()
        cursor = self._conn.execute(
            """
            UPDATE users
            SET nsfw_enabled = ?, updated_at = ?
            WHERE id = ?
            """,
            (1 if enabled else 0, now, user_id),
        )
        return cursor.rowcount > 0

    def set_locale(self, user_id: int, locale: str | None) -> bool:
        """Set user locale. Returns True if user exists."""
        now = _utcnow()
        cursor = self._conn.execute(
            """
            UPDATE users
            SET locale = ?, updated_at = ?
            WHERE id = ?
            """,
            (locale, now, user_id),
        )
        return cursor.rowcount > 0


# ============================================================================
# GenerationsRepository
# ============================================================================


class GenerationsRepository:
    """CRUD for generations table."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def create(
        self,
        user_id: int,
        mode: str,
        raw_prompt: str,
        final_prompt: str,
        model: str,
        width: int,
        height: int,
        steps: int,
        cfg_scale: float,
        negative_prompt: str | None = None,
        seed: int | None = None,
    ) -> Generation:
        """Insert a new generation in 'pending' status. Returns the new row."""
        now = _utcnow()
        cursor = self._conn.execute(
            """
            INSERT INTO generations (
                user_id, mode, raw_prompt, final_prompt, negative_prompt,
                model, width, height, steps, cfg_scale, seed,
                status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (
                user_id,
                mode,
                raw_prompt,
                final_prompt,
                negative_prompt,
                model,
                width,
                height,
                steps,
                cfg_scale,
                seed,
                now,
            ),
        )
        gen = self.get(cursor.lastrowid)
        assert gen is not None
        return gen

    def get(self, generation_id: int) -> Generation | None:
        cursor = self._conn.execute("SELECT * FROM generations WHERE id = ?", (generation_id,))
        row = cursor.fetchone()
        return _row_to_generation(row) if row else None

    def list_for_user(self, user_id: int, limit: int = 50) -> list[Generation]:
        """Most recent generations for a user, newest first."""
        cursor = self._conn.execute(
            """
            SELECT * FROM generations
            WHERE user_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (user_id, limit),
        )
        return [_row_to_generation(r) for r in cursor.fetchall()]

    def list_pending(self, limit: int = 100) -> list[Generation]:
        """Generations in non-terminal status (for recovery after restart)."""
        cursor = self._conn.execute(
            """
            SELECT * FROM generations
            WHERE status IN ('pending', 'submitting', 'in_progress')
            ORDER BY created_at ASC
            LIMIT ?
            """,
            (limit,),
        )
        return [_row_to_generation(r) for r in cursor.fetchall()]

    def update_status(
        self,
        generation_id: int,
        status: str,
        *,
        comfyui_prompt_id: str | None = None,
        error_message: str | None = None,
        image_filename: str | None = None,
        image_size_bytes: int | None = None,
        generation_time_ms: int | None = None,
    ) -> bool:
        """Update status (and optionally other fields). Returns True if row found."""
        # Build dynamic update based on what's provided
        sets = ["status = ?"]
        params: list[Any] = [status]

        if comfyui_prompt_id is not None:
            sets.append("comfyui_prompt_id = ?")
            params.append(comfyui_prompt_id)
        if error_message is not None:
            sets.append("error_message = ?")
            params.append(error_message)
        if image_filename is not None:
            sets.append("image_filename = ?")
            params.append(image_filename)
        if image_size_bytes is not None:
            sets.append("image_size_bytes = ?")
            params.append(image_size_bytes)
        if generation_time_ms is not None:
            sets.append("generation_time_ms = ?")
            params.append(generation_time_ms)
        if status in ("completed", "failed", "timeout", "cancelled"):
            sets.append("completed_at = ?")
            params.append(_utcnow())

        params.append(generation_id)
        cursor = self._conn.execute(
            f"UPDATE generations SET {', '.join(sets)} WHERE id = ?",
            params,
        )
        return cursor.rowcount > 0

    def update_seed(self, generation_id: int, seed: int) -> bool:
        """Update seed (set after generation completes, if it was random)."""
        cursor = self._conn.execute(
            "UPDATE generations SET seed = ? WHERE id = ?",
            (seed, generation_id),
        )
        return cursor.rowcount > 0

    def count_for_user(self, user_id: int) -> int:
        """Total generations for a user (for rate limiting / stats)."""
        cursor = self._conn.execute(
            "SELECT COUNT(*) AS n FROM generations WHERE user_id = ?",
            (user_id,),
        )
        return int(cursor.fetchone()["n"])

    def count_in_window(self, user_id: int, since_iso: str) -> int:
        """Generations since a given timestamp (for rate limiting)."""
        cursor = self._conn.execute(
            "SELECT COUNT(*) AS n FROM generations WHERE user_id = ? AND created_at >= ?",
            (user_id, since_iso),
        )
        return int(cursor.fetchone()["n"])

    def count_all_in_window(self, since_iso: str) -> int:
        """Generations across ALL users since a given timestamp.

        Used for global rate limiting (e.g. ``settings.global_per_hour_limit``).
        """
        cursor = self._conn.execute(
            "SELECT COUNT(*) AS n FROM generations WHERE created_at >= ?",
            (since_iso,),
        )
        return int(cursor.fetchone()["n"])

    def stats_summary(self, user_id: int) -> dict[str, int]:
        """Aggregate counts by status for a user."""
        cursor = self._conn.execute(
            """
            SELECT status, COUNT(*) AS n
            FROM generations
            WHERE user_id = ?
            GROUP BY status
            """,
            (user_id,),
        )
        return {row["status"]: int(row["n"]) for row in cursor.fetchall()}
