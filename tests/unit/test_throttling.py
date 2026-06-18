"""Tests for ThrottlingMiddleware."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from imagen.bot import ThrottlingMiddleware


class _FakeUser:
    def __init__(self, user_id: int) -> None:
        self.id = user_id


class _FakeMessage:
    """Minimal message-like object with .answer()."""

    def __init__(self) -> None:
        self.answered: list[str] = []

    async def answer(self, text: str) -> None:
        self.answered.append(text)


@pytest.mark.asyncio
async def test_allows_burst() -> None:
    """First N (burst) calls go through immediately."""
    mw = ThrottlingMiddleware(rate_limit=1.0, burst=3)
    user = _FakeUser(user_id=42)
    msg = _FakeMessage()
    data: dict[str, Any] = {"event_from_user": user, "bot": None}

    async def handler(event: Any, data: dict[str, Any]) -> str:
        return "called"

    # First 3 should pass (burst=3)
    for i in range(3):
        result = await mw(handler, msg, data)
        assert result == "called", f"call {i} should pass"

    assert msg.answered == []


@pytest.mark.asyncio
async def test_throttles_after_burst() -> None:
    """Calls beyond burst get throttled and message is sent."""
    mw = ThrottlingMiddleware(rate_limit=1.0, burst=2)
    user = _FakeUser(user_id=42)
    msg = _FakeMessage()
    data: dict[str, Any] = {"event_from_user": user, "bot": None}

    async def handler(event: Any, data: dict[str, Any]) -> str:
        return "called"

    # First 2 pass
    await mw(handler, msg, data)
    await mw(handler, msg, data)

    # 3rd should be throttled
    result = await mw(handler, msg, data)
    assert result is None  # blocked
    assert len(msg.answered) == 1
    assert "⏳" in msg.answered[0]


@pytest.mark.asyncio
async def test_no_user_passes_through() -> None:
    """If there's no user in data (e.g. inline query), don't throttle."""
    mw = ThrottlingMiddleware(rate_limit=1.0, burst=1)
    data: dict[str, Any] = {"event_from_user": None}
    msg = _FakeMessage()

    async def handler(event: Any, data: dict[str, Any]) -> str:
        return "called"

    for _ in range(5):
        result = await mw(handler, msg, data)
        assert result == "called"


@pytest.mark.asyncio
async def test_separate_users_have_separate_buckets() -> None:
    """User A's burst doesn't affect user B."""
    mw = ThrottlingMiddleware(rate_limit=1.0, burst=2)
    msg = _FakeMessage()

    async def handler(event: Any, data: dict[str, Any]) -> str:
        return "called"

    # User 1: 2 calls (uses full burst)
    await mw(handler, msg, {"event_from_user": _FakeUser(1), "bot": None})
    await mw(handler, msg, {"event_from_user": _FakeUser(1), "bot": None})

    # User 2: should still be able to call
    result = await mw(handler, msg, {"event_from_user": _FakeUser(2), "bot": None})
    assert result == "called"


@pytest.mark.asyncio
async def test_recovery_after_wait() -> None:
    """After waiting, the bucket recovers."""
    # burst=1 + rate=1.0 → limit=1 call per second
    mw = ThrottlingMiddleware(rate_limit=1.0, burst=1)
    user = _FakeUser(user_id=42)
    msg = _FakeMessage()

    async def handler(event: Any, data: dict[str, Any]) -> str:
        return "called"

    data: dict[str, Any] = {"event_from_user": user, "bot": None}

    # First call passes
    result = await mw(handler, msg, data)
    assert result == "called"

    # Second call (immediately) is throttled
    result = await mw(handler, msg, data)
    assert result is None

    # Wait for window to clear (1.2s > 1.0s window)
    await asyncio.sleep(1.2)

    # Now should pass again
    result = await mw(handler, msg, data)
    assert result == "called"


@pytest.mark.asyncio
async def test_uses_event_message_for_callback_query() -> None:
    """For CallbackQuery, the middleware should use event.message for reply."""
    mw = ThrottlingMiddleware(rate_limit=1.0, burst=1)
    user = _FakeUser(user_id=1)
    inner_msg = _FakeMessage()
    data: dict[str, Any] = {"event_from_user": user, "bot": None}

    class _CallbackQuery:
        message = inner_msg

    cq = _CallbackQuery()

    async def handler(event: Any, data: dict[str, Any]) -> str:
        return "called"

    await mw(handler, cq, data)  # pass
    await mw(handler, cq, data)  # throttle → uses cq.message.answer

    assert len(inner_msg.answered) == 1
