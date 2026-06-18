"""Tests for repository layer."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from imagen.db.database import open_connection
from imagen.db.migrations import run_migrations


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    """Fresh DB connection with migrations applied."""
    migrations_dir = Path(__file__).parent.parent.parent / "imagen" / "db" / "migrations"
    db_path = tmp_path / "test.db"
    connection = open_connection(db_path)
    run_migrations(connection, migrations_dir)
    yield connection
    connection.close()


def test_upsert_creates_new_user(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import UsersRepository

    repo = UsersRepository(conn)
    user = repo.upsert(user_id=123, username="alice", first_name="Alice", locale="en")

    assert user.id == 123
    assert user.username == "alice"
    assert user.first_name == "Alice"
    assert user.locale == "en"
    assert user.nsfw_enabled is False  # default
    assert user.created_at is not None
    assert user.updated_at is not None


def test_upsert_updates_existing_user(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import UsersRepository

    repo = UsersRepository(conn)
    repo.upsert(user_id=123, username="alice", first_name="Alice")
    updated = repo.upsert(user_id=123, username="alice2", first_name="Alice2", locale="ru")

    assert updated.username == "alice2"
    assert updated.first_name == "Alice2"
    assert updated.locale == "ru"


def test_upsert_preserves_nsfw_on_update(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import UsersRepository

    repo = UsersRepository(conn)
    user = repo.upsert(user_id=123, username="alice", first_name="Alice")
    repo.set_nsfw_enabled(user.id, True)
    updated = repo.upsert(user_id=123, username="alice_new", first_name="New")

    assert updated.nsfw_enabled is True  # preserved
    assert updated.username == "alice_new"


def test_get_user_nonexistent(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import UsersRepository

    repo = UsersRepository(conn)
    assert repo.get(999) is None


def test_set_nsfw_enabled(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import UsersRepository

    repo = UsersRepository(conn)
    user = repo.upsert(user_id=1, username="u", first_name="U")

    assert repo.set_nsfw_enabled(user.id, True) is True
    assert repo.get(user.id).nsfw_enabled is True

    assert repo.set_nsfw_enabled(user.id, False) is True
    assert repo.get(user.id).nsfw_enabled is False


def test_set_nsfw_nonexistent_user(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import UsersRepository

    repo = UsersRepository(conn)
    assert repo.set_nsfw_enabled(999, True) is False


def test_create_generation(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user = UsersRepository(conn).upsert(user_id=1, username="u", first_name="U")
    gen_repo = GenerationsRepository(conn)

    gen = gen_repo.create(
        user_id=user.id,
        mode="verbatim",
        raw_prompt="a cat",
        final_prompt="a cat",
        model="flux1",
        width=1024,
        height=1024,
        steps=20,
        cfg_scale=1.0,
    )

    assert gen.id > 0
    assert gen.user_id == user.id
    assert gen.status == "pending"
    assert gen.raw_prompt == "a cat"
    assert gen.final_prompt == "a cat"
    assert gen.negative_prompt is None
    assert gen.seed is None
    assert gen.comfyui_prompt_id is None
    assert gen.image_filename is None
    assert gen.completed_at is None


def test_create_generation_with_optional_fields(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user = UsersRepository(conn).upsert(user_id=1, username="u", first_name="U")
    gen_repo = GenerationsRepository(conn)

    gen = gen_repo.create(
        user_id=user.id,
        mode="polished",
        raw_prompt="a cat",
        final_prompt="a fluffy tabby cat, soft lighting, bokeh background",
        model="flux2",
        width=1024,
        height=1024,
        steps=28,
        cfg_scale=3.5,
        negative_prompt="ugly, blurry",
        seed=42,
    )

    assert gen.mode == "polished"
    assert gen.final_prompt == "a fluffy tabby cat, soft lighting, bokeh background"
    assert gen.negative_prompt == "ugly, blurry"
    assert gen.seed == 42


def test_update_status_to_submitting(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user = UsersRepository(conn).upsert(user_id=1, username="u", first_name="U")
    gen_repo = GenerationsRepository(conn)
    gen = gen_repo.create(
        user_id=user.id, mode="verbatim", raw_prompt="x", final_prompt="x",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )

    assert gen_repo.update_status(gen.id, "submitting", comfyui_prompt_id="abc-123") is True
    updated = gen_repo.get(gen.id)
    assert updated.status == "submitting"
    assert updated.comfyui_prompt_id == "abc-123"


def test_update_status_to_completed_sets_completed_at(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user = UsersRepository(conn).upsert(user_id=1, username="u", first_name="U")
    gen_repo = GenerationsRepository(conn)
    gen = gen_repo.create(
        user_id=user.id, mode="verbatim", raw_prompt="x", final_prompt="x",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )

    gen_repo.update_status(
        gen.id, "completed",
        image_filename="2026/06/abc.png",
        image_size_bytes=12345,
        generation_time_ms=30000,
    )
    updated = gen_repo.get(gen.id)
    assert updated.status == "completed"
    assert updated.image_filename == "2026/06/abc.png"
    assert updated.image_size_bytes == 12345
    assert updated.generation_time_ms == 30000
    assert updated.completed_at is not None


def test_update_status_to_failed(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user = UsersRepository(conn).upsert(user_id=1, username="u", first_name="U")
    gen_repo = GenerationsRepository(conn)
    gen = gen_repo.create(
        user_id=user.id, mode="verbatim", raw_prompt="x", final_prompt="x",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )

    gen_repo.update_status(gen.id, "failed", error_message="OOM")
    updated = gen_repo.get(gen.id)
    assert updated.status == "failed"
    assert updated.error_message == "OOM"
    assert updated.completed_at is not None


def test_update_status_nonexistent_returns_false(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository

    gen_repo = GenerationsRepository(conn)
    assert gen_repo.update_status(9999, "completed") is False


def test_update_seed(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user = UsersRepository(conn).upsert(user_id=1, username="u", first_name="U")
    gen_repo = GenerationsRepository(conn)
    gen = gen_repo.create(
        user_id=user.id, mode="verbatim", raw_prompt="x", final_prompt="x",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )

    assert gen_repo.update_seed(gen.id, 999) is True
    assert gen_repo.get(gen.id).seed == 999


def test_list_for_user_newest_first(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user1 = UsersRepository(conn).upsert(user_id=1, username="u1", first_name="U1")
    user2 = UsersRepository(conn).upsert(user_id=2, username="u2", first_name="U2")
    gen_repo = GenerationsRepository(conn)

    g1 = gen_repo.create(
        user_id=user1.id, mode="verbatim", raw_prompt="a", final_prompt="a",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )
    g2 = gen_repo.create(
        user_id=user1.id, mode="verbatim", raw_prompt="b", final_prompt="b",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )
    gen_repo.create(
        user_id=user2.id, mode="verbatim", raw_prompt="c", final_prompt="c",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )

    user1_gens = gen_repo.list_for_user(user1.id)
    assert len(user1_gens) == 2
    # Newest first
    assert user1_gens[0].id == g2.id
    assert user1_gens[1].id == g1.id


def test_list_for_user_limit(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user = UsersRepository(conn).upsert(user_id=1, username="u", first_name="U")
    gen_repo = GenerationsRepository(conn)
    for i in range(5):
        gen_repo.create(
            user_id=user.id, mode="verbatim", raw_prompt=f"p{i}", final_prompt=f"p{i}",
            model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
        )

    assert len(gen_repo.list_for_user(user.id, limit=3)) == 3


def test_list_pending(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user = UsersRepository(conn).upsert(user_id=1, username="u", first_name="U")
    gen_repo = GenerationsRepository(conn)

    g1 = gen_repo.create(
        user_id=user.id, mode="verbatim", raw_prompt="a", final_prompt="a",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )
    g2 = gen_repo.create(
        user_id=user.id, mode="verbatim", raw_prompt="b", final_prompt="b",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )
    g3 = gen_repo.create(
        user_id=user.id, mode="verbatim", raw_prompt="c", final_prompt="c",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )
    gen_repo.update_status(g1.id, "completed")
    gen_repo.update_status(g2.id, "failed", error_message="x")
    # g3 stays pending

    pending = gen_repo.list_pending()
    assert len(pending) == 1
    assert pending[0].id == g3.id


def test_count_for_user(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user1 = UsersRepository(conn).upsert(user_id=1, username="u1", first_name="U1")
    user2 = UsersRepository(conn).upsert(user_id=2, username="u2", first_name="U2")
    gen_repo = GenerationsRepository(conn)

    for _ in range(3):
        gen_repo.create(
            user_id=user1.id, mode="verbatim", raw_prompt="x", final_prompt="x",
            model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
        )
    gen_repo.create(
        user_id=user2.id, mode="verbatim", raw_prompt="x", final_prompt="x",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )

    assert gen_repo.count_for_user(user1.id) == 3
    assert gen_repo.count_for_user(user2.id) == 1


def test_count_in_window(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user = UsersRepository(conn).upsert(user_id=1, username="u", first_name="U")
    gen_repo = GenerationsRepository(conn)

    for _ in range(3):
        gen_repo.create(
            user_id=user.id, mode="verbatim", raw_prompt="x", final_prompt="x",
            model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
        )

    # All are "now" so any recent timestamp should match
    since = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    assert gen_repo.count_in_window(user.id, since) == 3

    # Future timestamp matches nothing
    future = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    assert gen_repo.count_in_window(user.id, future) == 0


def test_stats_summary(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user = UsersRepository(conn).upsert(user_id=1, username="u", first_name="U")
    gen_repo = GenerationsRepository(conn)

    g1 = gen_repo.create(
        user_id=user.id, mode="verbatim", raw_prompt="a", final_prompt="a",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )
    g2 = gen_repo.create(
        user_id=user.id, mode="verbatim", raw_prompt="b", final_prompt="b",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )
    gen_repo.create(
        user_id=user.id, mode="verbatim", raw_prompt="c", final_prompt="c",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )
    gen_repo.update_status(g1.id, "completed")
    gen_repo.update_status(g2.id, "failed", error_message="x")
    # Third gen stays pending

    stats = gen_repo.stats_summary(user.id)
    assert stats == {"pending": 1, "completed": 1, "failed": 1}


def test_generation_is_terminal_property(conn: sqlite3.Connection) -> None:
    from imagen.db.repository import GenerationsRepository, UsersRepository

    user = UsersRepository(conn).upsert(user_id=1, username="u", first_name="U")
    gen_repo = GenerationsRepository(conn)
    gen = gen_repo.create(
        user_id=user.id, mode="verbatim", raw_prompt="x", final_prompt="x",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )

    assert gen.is_terminal is False
    gen_repo.update_status(gen.id, "completed")
    assert gen_repo.get(gen.id).is_terminal is True

    gen2 = gen_repo.create(
        user_id=user.id, mode="verbatim", raw_prompt="y", final_prompt="y",
        model="flux1", width=512, height=512, steps=10, cfg_scale=1.0,
    )
    gen_repo.update_status(gen2.id, "failed", error_message="x")
    assert gen_repo.get(gen2.id).is_terminal is True
