"""Tests for _format_completion_caption (Code 4.3 in audit).

Regression: caption showed ``outcome.polished.raw[:20]+"..."`` (first 20
chars of raw prompt) under the ``seed=`` field. Real seed was never shown
to the user. Now caption carries the real ``seed`` value.
"""

from __future__ import annotations

from imagen.bot.handlers import _format_completion_caption


def test_caption_includes_seed_when_present() -> None:
    cap = _format_completion_caption(
        duration_sec=12.3,
        mode="polished",
        was_polished=True,
        model="flux1",
        steps=20,
        resolution="1024x1024",
        seed=13001,
    )
    assert "13001" in cap
    # Old bug: "a polished prompt" raw[:20] was being rendered under seed=
    assert "raw prompt text" not in cap


def test_caption_omits_seed_when_none() -> None:
    cap = _format_completion_caption(
        duration_sec=5.0,
        mode="verbatim",
        was_polished=False,
        model="flux2",
        steps=28,
        resolution="1024x1024",
        seed=None,
    )
    # No seed: marker should not appear (no clutter)
    assert "🎲" not in cap
    assert "seed:" not in cap


def test_caption_default_seed_none() -> None:
    """seed kwarg is optional; omitting it == None."""
    cap = _format_completion_caption(
        duration_sec=5.0,
        mode="verbatim",
        was_polished=False,
    )
    assert "🎲" not in cap


def test_caption_contains_core_fields() -> None:
    cap = _format_completion_caption(
        duration_sec=8.0,
        mode="polished",
        was_polished=True,
        model="flux1",
        steps=20,
        resolution="1024x1024",
        seed=999,
    )
    # time
    assert "8.0" in cap
    # model
    assert "flux1" in cap
    # steps
    assert "20" in cap
    # resolution
    assert "1024x1024" in cap
    # mode badge
    assert "polished" in cap
    # seed
    assert "999" in cap
