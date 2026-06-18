"""Tests for GenerationOutcome.__repr__ (Code 4.1 in audit).

Regression: ``f"{self.duration_sec:.1f}s"`` raised TypeError when
``duration_sec`` was None (the field is Optional[float]). Now falls back to
"n/a" so logs and debug printing never crash.
"""

from __future__ import annotations

from pathlib import Path

from imagen.services.orchestrator import GenerationOutcome


def test_repr_success_with_duration() -> None:
    o = GenerationOutcome(
        success=True,
        generation_id=42,
        image_path=Path("/tmp/x.png"),
        duration_sec=12.3,
    )
    r = repr(o)
    assert "success=True" in r
    assert "42" in r
    assert "12.3s" in r
    # No crash on format spec


def test_repr_success_with_none_duration() -> None:
    """The bug: format spec on None crashed with TypeError."""
    o = GenerationOutcome(
        success=True,
        generation_id=7,
        image_path=Path("/tmp/x.png"),
        duration_sec=None,
    )
    r = repr(o)
    # Must not raise; must clearly indicate unknown duration
    assert "success=True" in r
    assert "7" in r
    assert "n/a" in r


def test_repr_failure() -> None:
    o = GenerationOutcome(success=False, error="boom")
    r = repr(o)
    assert "success=False" in r
    assert "boom" in r


def test_repr_minimal_success() -> None:
    """All optional fields None — must not raise."""
    o = GenerationOutcome(success=True)
    r = repr(o)
    assert "success=True" in r
    assert "n/a" in r
