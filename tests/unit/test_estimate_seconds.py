"""Tests for _estimate_seconds (Code 4.2 in audit).

Regression: the function was hard-coded to ``flux1`` vs everything-else.
Adding a new model (SDXL, etc.) silently used the ``flux2`` heuristic and
gave wildly wrong UX estimates. Now uses a per-model dict with a sane
default for unknown models.
"""

from __future__ import annotations

import pytest

from imagen.bot.handlers import _estimate_seconds


def test_flux1_default_steps() -> None:
    # steps <= 0 → use model default (20) × 1.5s = 30s
    assert _estimate_seconds("flux1", 0) == 30
    assert _estimate_seconds("flux1", -5) == 30


def test_flux2_default_steps() -> None:
    # default 28 × 2.5s = 70s
    assert _estimate_seconds("flux2", 0) == 70


def test_sdxl_default_steps() -> None:
    # default 30 × 0.8s = 24s
    assert _estimate_seconds("sdxl", 0) == 24


def test_explicit_steps_overrides_default() -> None:
    # 10 steps × 2.5s = 25s for flux2
    assert _estimate_seconds("flux2", 10) == 25
    # 50 steps × 1.5s = 75s for flux1
    assert _estimate_seconds("flux1", 50) == 75


def test_unknown_model_falls_back_to_flux2() -> None:
    """Unknown model should not crash; use a safe-ish default."""
    # 10 steps × 2.5s = 25s
    assert _estimate_seconds("sdxl_turbo", 10) == 25
    # 0 steps → default 20 × 2.5s = 50s (uses fallback default steps)
    assert _estimate_seconds("foo_model", 0) == 50


@pytest.mark.parametrize(
    "model,steps,expected",
    [
        ("flux1", 20, 30),
        ("flux2", 28, 70),
        ("sdxl", 30, 24),
    ],
)
def test_table_driven(model: str, steps: int, expected: int) -> None:
    assert _estimate_seconds(model, steps) == expected
