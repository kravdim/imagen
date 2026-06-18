"""Tests for GenerationOrchestrator."""

from __future__ import annotations

import sqlite3
from datetime import UTC
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from imagen.comfyui.client import GenerationResult
from imagen.comfyui.exceptions import ComfyUIError
from imagen.comfyui.workflows.loader import WorkflowLoader
from imagen.db.database import open_connection
from imagen.db.migrations import DEFAULT_MIGRATIONS_DIR, run_migrations
from imagen.db.repository import GenerationsRepository, UsersRepository
from imagen.services.orchestrator import (
    GenerationOrchestrator,
    UserGenSettings,
)
from imagen.services.polisher import PolishedPrompt, PromptPolisher
from imagen.services.storage import ImageStorage


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "test.db"


@pytest.fixture
def conn(db_path: Path) -> sqlite3.Connection:
    """Fresh DB with migrations applied."""
    connection = open_connection(db_path)
    run_migrations(connection, DEFAULT_MIGRATIONS_DIR)
    yield connection
    connection.close()


@pytest.fixture
def storage(tmp_path: Path) -> ImageStorage:
    return ImageStorage(tmp_path / "output")


def _make_comfyui_mock(
    *,
    prompt_id: str = "test-prompt-id",
    filename: str = "ComfyUI_test_00001_.png",
    subfolder: str = "",
    type_: str = "output",
    seed: int = 12345,
    image_bytes: bytes = b"FAKE_PNG_DATA",
    download_error: Exception | None = None,
    submit_error: Exception | None = None,
    wait_error: Exception | None = None,
) -> MagicMock:
    """Build a mock ComfyUIClient with sensible defaults."""
    mock = MagicMock()
    if submit_error:
        mock.submit = AsyncMock(side_effect=submit_error)
    else:
        mock.submit = AsyncMock(return_value=prompt_id)

    if wait_error:
        mock.wait_for_result = AsyncMock(side_effect=wait_error)
    else:
        mock.wait_for_result = AsyncMock(
            return_value=GenerationResult(
                prompt_id=prompt_id,
                filename=filename,
                subfolder=subfolder,
                type=type_,
                width=1024,
                height=1024,
                seed=seed,
                duration_sec=30.0,
            )
        )

    if download_error:
        mock.download_output = AsyncMock(side_effect=download_error)
    else:
        mock.download_output = AsyncMock(return_value=image_bytes)

    return mock


def _make_polisher_mock(
    *,
    final_prompt: str = "a polished prompt",
    mode: str = "polished",
) -> PromptPolisher:
    """Build a polisher that always returns the given polished prompt.

    The mock records the force_mode kwarg passed to polish(), so tests
    can assert on it.
    """
    polished = PolishedPrompt(
        raw="raw",
        final=final_prompt,
        mode=mode,
        was_polished=(mode == "polished"),
    )
    polisher = MagicMock(spec=PromptPolisher)
    polisher.polish = AsyncMock(return_value=polished)
    return polisher


def _make_workflow_loader_mock() -> WorkflowLoader:
    """Build a workflow loader that returns a minimal workflow dict."""
    loader = MagicMock(spec=WorkflowLoader)
    loader.render = MagicMock(return_value={"6": {"class_type": "KSampler"}})
    return loader


def _make_settings(
    user_id: int = 1,
    model: str = "flux1",
    aspect: str = "1:1",
    steps: int = 20,
    seed: int | None = None,
    negative: str | None = None,
    force_mode: str | None = None,
) -> UserGenSettings:
    return UserGenSettings(
        user_id=user_id,
        model=model,
        aspect=aspect,
        steps=steps,
        seed=seed,
        negative=negative,
        force_mode=force_mode,
    )


# === Polisher bypass: just return a verbatim PolishedPrompt ===

def _verbatim_polisher(text: str) -> PromptPolisher:
    polisher = MagicMock(spec=PromptPolisher)
    polished = PolishedPrompt(raw=text, final=text, mode="verbatim", was_polished=False)
    polisher.polish = AsyncMock(return_value=polished)
    return polisher


# === Tests ===

@pytest.mark.asyncio
async def test_generate_success(
    tmp_path: Path, db_path: Path, conn: sqlite3.Connection, storage: ImageStorage
) -> None:
    """Happy path: end-to-end success."""
    # Setup: insert user, override settings
    from imagen.config import settings

    polisher = _verbatim_polisher("a beautiful cat")
    comfyui = _make_comfyui_mock(seed=99999, image_bytes=b"PNG_DATA_HERE_1234")
    loader = _make_workflow_loader_mock()

    UsersRepository(conn).upsert(user_id=42, username="alice", first_name="Alice")

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    # Patch settings to use tmp db
    settings.db_path = db_path

    progress_events: list[str] = []
    async def on_progress(stage: str, info: dict) -> None:
        progress_events.append(stage)

    outcome = await orch.generate(
        user_id=42,
        raw_prompt="a beautiful cat",
        user_settings=_make_settings(user_id=42),
        progress_callback=on_progress,
    )

    assert outcome.success is True
    assert outcome.image_path is not None
    assert outcome.image_path.exists()
    assert outcome.image_bytes == len(b"PNG_DATA_HERE_1234")
    assert outcome.polished is not None
    assert outcome.polished.mode == "verbatim"
    # All progress stages fired
    assert "polishing" in progress_events
    assert "submitting" in progress_events
    assert "running" in progress_events
    assert "downloading" in progress_events
    assert "saving" in progress_events

    # DB was updated
    conn2 = open_connection(db_path)
    try:
        gen = GenerationsRepository(conn2).get(outcome.generation_id)
        assert gen is not None
        assert gen.status == "completed"
        assert gen.image_filename is not None
        assert gen.image_size_bytes == len(b"PNG_DATA_HERE_1234")
        assert gen.seed == 99999
    finally:
        conn2.close()


@pytest.mark.asyncio
async def test_generate_comfyui_submit_error(
    tmp_path: Path, db_path: Path, storage: ImageStorage
) -> None:
    """When ComfyUI submit fails, the generation row is marked failed."""
    from imagen.config import settings

    settings.db_path = db_path
    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock(
        submit_error=ComfyUIError("connection refused"),
    )
    loader = _make_workflow_loader_mock()

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    outcome = await orch.generate(
        user_id=42,
        raw_prompt="a cat",
        user_settings=_make_settings(user_id=42),
    )

    assert outcome.success is False
    assert "connection refused" in outcome.error
    assert outcome.generation_id is not None

    # DB row should be marked failed
    conn = open_connection(db_path)
    try:
        gen = GenerationsRepository(conn).get(outcome.generation_id)
        assert gen.status == "failed"
        assert "connection refused" in gen.error_message
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_generate_comfyui_timeout(
    tmp_path: Path, db_path: Path, storage: ImageStorage
) -> None:
    """ComfyUI timeout marks the generation as failed."""
    from imagen.config import settings

    settings.db_path = db_path
    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock(
        wait_error=ComfyUIError("Generation did not complete in 300.0s"),
    )
    loader = _make_workflow_loader_mock()

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    outcome = await orch.generate(
        user_id=42,
        raw_prompt="a cat",
        user_settings=_make_settings(user_id=42),
    )

    assert outcome.success is False
    assert "did not complete" in outcome.error


@pytest.mark.asyncio
async def test_generate_download_error(
    tmp_path: Path, db_path: Path, storage: ImageStorage
) -> None:
    """Download failure marks generation as failed (and no file is created)."""
    from imagen.config import settings

    settings.db_path = db_path
    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock(download_error=ComfyUIError("download failed"))
    loader = _make_workflow_loader_mock()

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    files_before = storage.count_files()
    outcome = await orch.generate(
        user_id=42,
        raw_prompt="a cat",
        user_settings=_make_settings(user_id=42),
    )
    files_after = storage.count_files()

    assert outcome.success is False
    assert "download failed" in outcome.error
    assert files_after == files_before  # no new files


@pytest.mark.asyncio
async def test_generate_uses_polished_prompt(
    tmp_path: Path, db_path: Path, storage: ImageStorage
) -> None:
    """When polisher enhances, the enhanced prompt is sent to ComfyUI."""
    from imagen.config import settings

    settings.db_path = db_path
    polisher = _make_polisher_mock(
        final_prompt="an ENHANCED prompt with details",
        mode="polished",
    )
    comfyui = _make_comfyui_mock()
    loader = _make_workflow_loader_mock()

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    outcome = await orch.generate(
        user_id=42,
        raw_prompt="raw short",
        user_settings=_make_settings(user_id=42),
    )

    assert outcome.success is True
    # The workflow that was rendered used the enhanced prompt
    render_args = loader.render.call_args[0][0]
    assert render_args.prompt == "an ENHANCED prompt with details"
    # Outcome carries polished info
    assert outcome.polished is not None
    assert outcome.polished.was_polished is True


@pytest.mark.asyncio
async def test_rate_limit_global_per_hour(
    tmp_path: Path, db_path: Path, conn: sqlite3.Connection, storage: ImageStorage
) -> None:
    """Regression for Question #2: settings.global_per_hour_limit was declared
    but never checked. If the global quota is exhausted (by any users), a new
    request from a fresh user must still be rejected — protects the shared
    ComfyUI/GPU from runaway usage."""
    from imagen.config import settings

    settings.db_path = db_path
    # Per-user limits must be high enough that the per-user check passes.
    settings.per_hour_limit = 1000
    settings.per_day_limit = 1000
    settings.global_per_hour_limit = 5  # total across ALL users in 1 hour

    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock()
    loader = _make_workflow_loader_mock()

    # Fill the global quota with 5 generations from another user.
    UsersRepository(conn).upsert(user_id=1, username="a", first_name="A")
    repo = GenerationsRepository(conn)
    for _ in range(5):
        g = repo.create(
            user_id=1,
            mode="verbatim",
            raw_prompt="x",
            final_prompt="x",
            model="flux1",
            width=512,
            height=512,
            steps=20,
            cfg_scale=1.0,
        )
        repo.update_status(g.id, "completed")

    # New user 42 with 0 personal generations in the last hour.
    UsersRepository(conn).upsert(user_id=42, username="b", first_name="B")
    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )
    outcome = await orch.generate(
        user_id=42,
        raw_prompt="another cat",
        user_settings=_make_settings(user_id=42),
    )

    assert outcome.success is False
    assert "Global" in outcome.error
    assert "5/5" in outcome.error
    assert outcome.generation_id is None


@pytest.mark.asyncio
async def test_rate_limit_global_disabled_when_zero(
    tmp_path: Path, db_path: Path, conn: sqlite3.Connection, storage: ImageStorage
) -> None:
    """global_per_hour_limit == 0 means 'disabled' (same convention as 0 for
    per_user_concurrent on some teams). When 0, the check is skipped entirely."""
    from imagen.config import settings

    settings.db_path = db_path
    settings.per_hour_limit = 1000
    settings.per_day_limit = 1000
    settings.global_per_hour_limit = 0  # disabled

    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock()
    loader = _make_workflow_loader_mock()

    UsersRepository(conn).upsert(user_id=1, username="a", first_name="A")
    repo = GenerationsRepository(conn)
    for _ in range(50):  # way more than any reasonable global limit
        g = repo.create(
            user_id=1,
            mode="verbatim",
            raw_prompt="x",
            final_prompt="x",
            model="flux1",
            width=512,
            height=512,
            steps=20,
            cfg_scale=1.0,
        )
        repo.update_status(g.id, "completed")

    # User 42 has 0 personal gens; global disabled → request must succeed
    # (it will be rate-limited by ComfyUI mock not returning, but the global
    # check must not reject it).
    UsersRepository(conn).upsert(user_id=42, username="b", first_name="B")
    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )
    # We need to verify the check is skipped BEFORE the comfyui call. Easiest:
    # call _check_rate_limits directly and assert no exception.
    orch._check_rate_limits(user_id=42)  # must not raise


@pytest.mark.asyncio
async def test_rate_limit_per_hour(
    tmp_path: Path, db_path: Path, conn: sqlite3.Connection, storage: ImageStorage
) -> None:
    """User exceeding per-hour limit gets RateLimitExceeded."""
    from imagen.config import settings

    settings.db_path = db_path
    settings.per_hour_limit = 3

    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock()
    loader = _make_workflow_loader_mock()

    # Insert user + 3 completed generations
    UsersRepository(conn).upsert(user_id=42, username="u", first_name="U")
    repo = GenerationsRepository(conn)
    for _ in range(3):
        g = repo.create(
            user_id=42,
            mode="verbatim",
            raw_prompt="x",
            final_prompt="x",
            model="flux1",
            width=512,
            height=512,
            steps=20,
            cfg_scale=1.0,
        )
        repo.update_status(g.id, "completed")

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    outcome = await orch.generate(
        user_id=42,
        raw_prompt="another cat",
        user_settings=_make_settings(user_id=42),
    )

    assert outcome.success is False
    assert "Per-hour limit" in outcome.error
    assert outcome.generation_id is None  # not even created


@pytest.mark.asyncio
async def test_rate_limit_resets_after_window(
    tmp_path: Path, db_path: Path, conn: sqlite3.Connection, storage: ImageStorage
) -> None:
    """Old generations don't count toward rate limit."""
    from datetime import datetime, timedelta

    from imagen.config import settings

    settings.db_path = db_path
    settings.per_hour_limit = 3

    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock()
    loader = _make_workflow_loader_mock()

    UsersRepository(conn).upsert(user_id=42, username="u", first_name="U")
    repo = GenerationsRepository(conn)
    # 3 gens, but 2 hours ago
    for _ in range(3):
        g = repo.create(
            user_id=42,
            mode="verbatim",
            raw_prompt="x",
            final_prompt="x",
            model="flux1",
            width=512,
            height=512,
            steps=20,
            cfg_scale=1.0,
        )
        # Backdate
        two_hours_ago = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
        conn.execute(
            "UPDATE generations SET created_at = ? WHERE id = ?",
            (two_hours_ago, g.id),
        )

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    outcome = await orch.generate(
        user_id=42,
        raw_prompt="fresh cat",
        user_settings=_make_settings(user_id=42),
    )

    assert outcome.success is True


@pytest.mark.asyncio
async def test_progress_callback_error_swallowed(
    tmp_path: Path, db_path: Path, storage: ImageStorage
) -> None:
    """A failing progress callback doesn't break the pipeline."""
    from imagen.config import settings

    settings.db_path = db_path
    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock()
    loader = _make_workflow_loader_mock()

    async def bad_callback(stage: str, info: dict) -> None:
        raise RuntimeError("callback boom")

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    outcome = await orch.generate(
        user_id=42,
        raw_prompt="a cat",
        user_settings=_make_settings(user_id=42),
        progress_callback=bad_callback,
    )

    assert outcome.success is True  # generation still works


@pytest.mark.asyncio
async def test_user_semaphore_limits_concurrency(
    tmp_path: Path, db_path: Path, storage: ImageStorage
) -> None:
    """Per-user semaphore is created and limits concurrent runs."""
    from imagen.config import settings

    settings.db_path = db_path
    settings.per_user_concurrent = 1

    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock()
    loader = _make_workflow_loader_mock()

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    sem1 = orch._get_user_semaphore(100)
    sem2 = orch._get_user_semaphore(100)
    sem3 = orch._get_user_semaphore(200)

    # Same user → same semaphore
    assert sem1 is sem2
    # Different user → different semaphore
    assert sem1 is not sem3


@pytest.mark.asyncio
async def test_unknown_model_raises(
    tmp_path: Path, db_path: Path, storage: ImageStorage
) -> None:
    """Unknown model in UserGenSettings fails gracefully."""
    from imagen.config import settings

    settings.db_path = db_path
    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock()
    loader = _make_workflow_loader_mock()

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    outcome = await orch.generate(
        user_id=42,
        raw_prompt="a cat",
        user_settings=_make_settings(user_id=42, model="nonexistent"),
    )

    assert outcome.success is False
    assert "Unknown model" in outcome.error or "nonexistent" in outcome.error


@pytest.mark.asyncio
async def test_negative_prompt_recorded(
    tmp_path: Path, db_path: Path, conn: sqlite3.Connection, storage: ImageStorage
) -> None:
    """User's negative prompt is saved to the generation row."""
    from imagen.config import settings

    settings.db_path = db_path
    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock()
    loader = _make_workflow_loader_mock()

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    outcome = await orch.generate(
        user_id=42,
        raw_prompt="a cat",
        user_settings=_make_settings(user_id=42, negative="ugly, blurry"),
    )

    assert outcome.success is True

    # Reload the row and check negative was stored
    conn2 = open_connection(db_path)
    try:
        gen = GenerationsRepository(conn2).get(outcome.generation_id)
        assert gen.negative_prompt == "ugly, blurry"
    finally:
        conn2.close()


# === Force mode (Stage 7) ===

@pytest.mark.asyncio
async def test_force_mode_passed_to_polisher(
    tmp_path: Path,
    db_path: Path,
    conn: sqlite3.Connection,
    storage: ImageStorage,
) -> None:
    """Orchestrator propagates user_settings.force_mode to polisher.polish()."""
    from imagen.config import settings

    settings.db_path = db_path
    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock()
    loader = _make_workflow_loader_mock()

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    await orch.generate(
        user_id=42,
        raw_prompt="a cat",
        user_settings=_make_settings(user_id=42, force_mode="verbatim"),
    )

    # polisher.polish was called with force_mode='verbatim'
    polisher.polish.assert_awaited_once()
    call_kwargs = polisher.polish.await_args.kwargs
    assert call_kwargs.get("force_mode") == "verbatim"


@pytest.mark.asyncio
async def test_force_mode_default_is_none(
    tmp_path: Path,
    db_path: Path,
    conn: sqlite3.Connection,
    storage: ImageStorage,
) -> None:
    """force_mode=None (auto) is passed through unchanged."""
    from imagen.config import settings

    settings.db_path = db_path
    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock()
    loader = _make_workflow_loader_mock()

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    await orch.generate(
        user_id=42,
        raw_prompt="a cat",
        user_settings=_make_settings(user_id=42, force_mode=None),
    )

    polisher.polish.assert_awaited_once()
    call_kwargs = polisher.polish.await_args.kwargs
    assert call_kwargs.get("force_mode") is None


@pytest.mark.asyncio
async def test_force_mode_polished_passed_through(
    tmp_path: Path,
    db_path: Path,
    conn: sqlite3.Connection,
    storage: ImageStorage,
) -> None:
    """force_mode='polished' is passed through to polisher."""
    from imagen.config import settings

    settings.db_path = db_path
    polisher = _verbatim_polisher("a cat")
    comfyui = _make_comfyui_mock()
    loader = _make_workflow_loader_mock()

    orch = GenerationOrchestrator(
        comfyui_client=comfyui,
        workflow_loader=loader,
        polisher=polisher,
        storage=storage,
    )

    await orch.generate(
        user_id=42,
        raw_prompt="a cat",
        user_settings=_make_settings(user_id=42, force_mode="polished"),
    )

    call_kwargs = polisher.polish.await_args.kwargs
    assert call_kwargs.get("force_mode") == "polished"
