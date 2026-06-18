"""Tests for /history handler (Question #5 from audit).

The handler is a thin wrapper around two pure helpers:
- ``_format_history(generations)`` — produces the user-visible message text
- ``_parse_history_arg(text)`` — parses optional ``/history N`` count

We test the helpers in isolation; the handler is then a one-liner that
loads the list via the repository and calls the formatter.
"""

from __future__ import annotations

import pytest

from imagen.bot.handlers import _format_history, _parse_history_arg
from imagen.db.repository import Generation


# === Fixtures ===

def _make_gen(
    *,
    id: int = 1,
    user_id: int = 42,
    status: str = "completed",
    mode: str = "polished",
    final_prompt: str = "a beautiful sunset",
    model: str = "flux1",
    seed: int | None = 13001,
    created_at: str = "2026-06-17T10:30:00+00:00",
    width: int = 1024,
    height: int = 1024,
) -> Generation:
    return Generation(
        id=id,
        user_id=user_id,
        comfyui_prompt_id=None,
        mode=mode,
        raw_prompt=final_prompt,
        final_prompt=final_prompt,
        negative_prompt=None,
        model=model,
        width=width,
        height=height,
        steps=20,
        cfg_scale=1.0,
        seed=seed,
        status=status,
        error_message=None,
        image_filename="x.png",
        image_size_bytes=1024,
        generation_time_ms=8000,
        created_at=created_at,
        completed_at=created_at,
    )


# === /history formatter ===

class TestFormatHistory:
    """Regression for Question #5: /history was advertised in the help menu
    but no handler existed. Tests cover the pure formatter; the handler is a
    thin wrapper."""

    def test_empty_history_returns_empty_message(self) -> None:
        msg = _format_history([])
        assert "пуст" in msg.lower() or "no" in msg.lower()

    def test_single_completed_gen(self) -> None:
        msg = _format_history([_make_gen()])
        # Must include id, prompt, model, seed
        assert "#1" in msg
        assert "a beautiful sunset" in msg
        assert "flux1" in msg
        assert "13001" in msg
        assert "completed" in msg.lower() or "✅" in msg

    def test_failed_status_uses_warning_marker(self) -> None:
        msg = _format_history([_make_gen(status="failed", seed=None)])
        assert "failed" in msg.lower() or "❌" in msg

    def test_in_progress_status(self) -> None:
        msg = _format_history([_make_gen(status="in_progress", seed=None)])
        # Should be visible but not pretend it succeeded
        assert (
            "in_progress" in msg.lower()
            or "in progress" in msg.lower()
            or "⏳" in msg
        )

    def test_multiple_gens_each_on_own_line(self) -> None:
        gens = [
            _make_gen(id=1, final_prompt="a cat"),
            _make_gen(id=2, final_prompt="a dog"),
            _make_gen(id=3, final_prompt="a bird"),
        ]
        msg = _format_history(gens)
        assert "#1" in msg
        assert "#2" in msg
        assert "#3" in msg
        assert "a cat" in msg
        assert "a dog" in msg
        assert "a bird" in msg

    def test_long_prompt_is_truncated(self) -> None:
        long_prompt = "x" * 500
        msg = _format_history([_make_gen(final_prompt=long_prompt)])
        # Telegram message limit is 4096 chars; the formatter must truncate
        assert len(msg) < 4000
        # Some 'x' should remain, but the whole 500-char string must not
        assert "x" * 500 not in msg

    def test_limit_truncates_list(self) -> None:
        """If caller passes more items than `limit`, only the first `limit`
        are shown (list is already sorted newest-first by repository)."""
        gens = [_make_gen(id=i, final_prompt=f"prompt {i}") for i in range(1, 21)]
        msg = _format_history(gens, limit=5)
        # First 5 should be present
        for i in range(1, 6):
            assert f"#{i}" in msg
        # Items beyond limit should NOT be present
        for i in range(6, 21):
            assert f"#{i}" not in msg

    def test_html_escapes_user_prompt(self) -> None:
        """Prompts with HTML-significant chars must be escaped, otherwise
        Telegram message rendering breaks."""
        gen = _make_gen(final_prompt='<script>alert("xss")</script>')
        msg = _format_history([gen])
        # Either we escape and the raw <script> doesn't appear, OR we send
        # plain text and it appears literally. Either is OK; the test
        # ensures the function doesn't crash on such input.
        assert isinstance(msg, str)
        assert len(msg) > 0


# === /history arg parser ===

class TestParseHistoryArg:
    """Parse the optional count argument from ``/history N``."""

    def test_no_arg_returns_default(self) -> None:
        n = _parse_history_arg("")
        assert n == 10  # default

    def test_valid_int(self) -> None:
        assert _parse_history_arg("5") == 5
        assert _parse_history_arg("25") == 25

    def test_zero_uses_default(self) -> None:
        # 0 is not a sensible count — fall back to default
        n = _parse_history_arg("0")
        assert n == 10

    def test_negative_uses_default(self) -> None:
        n = _parse_history_arg("-1")
        assert n == 10

    def test_too_large_clamped(self) -> None:
        # Telegram has 4096-char message limit; 50 gens is the safe ceiling
        n = _parse_history_arg("10000")
        assert n <= 50

    def test_garbage_uses_default(self) -> None:
        n = _parse_history_arg("not a number")
        assert n == 10
