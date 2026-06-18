"""Tests for user settings store."""

from __future__ import annotations

from imagen.bot.user_settings import UserSettings, UserSettingsStore


def test_default_settings() -> None:
    s = UserSettings(user_id=42)
    assert s.user_id == 42
    assert s.model == "flux1"  # from default
    assert s.aspect == "1:1"
    assert s.steps == 0
    assert s.seed is None
    assert s.negative is None


def test_with_methods() -> None:
    s = UserSettings(user_id=1)
    s2 = s.with_model("flux2").with_aspect("16:9").with_steps(30)
    s3 = s2.with_seed(12345).with_negative("ugly, blurry")
    assert s3.model == "flux2"
    assert s3.aspect == "16:9"
    assert s3.steps == 30
    assert s3.seed == 12345
    assert s3.negative == "ugly, blurry"
    # Original unchanged (frozen)
    assert s.model == "flux1"
    assert s.steps == 0


def test_default_force_mode_is_none() -> None:
    """Stage 7: force_mode defaults to None (auto)."""
    s = UserSettings(user_id=1)
    assert s.force_mode is None


def test_with_force_mode() -> None:
    """Stage 7: with_force_mode updates the field."""
    s = UserSettings(user_id=1)
    s_polished = s.with_force_mode("polished")
    assert s_polished.force_mode == "polished"
    s_verbatim = s.with_force_mode("verbatim")
    assert s_verbatim.force_mode == "verbatim"
    # None to reset
    s_reset = s_polished.with_force_mode(None)
    assert s_reset.force_mode is None


def test_store_update_force_mode() -> None:
    """Stage 7: store.update accepts force_mode."""
    store = UserSettingsStore()
    s = store.update(1, force_mode="polished")
    assert s.force_mode == "polished"
    s2 = store.update(1, force_mode=None)
    assert s2.force_mode is None


def test_with_methods_chain_with_force_mode() -> None:
    """Stage 7: force_mode composes with other with_* methods."""
    s = UserSettings(user_id=1)
    s_full = (
        s.with_model("flux2")
        .with_aspect("16:9")
        .with_steps(30)
        .with_seed(42)
        .with_force_mode("polished")
    )
    assert s_full.model == "flux2"
    assert s_full.aspect == "16:9"
    assert s_full.steps == 30
    assert s_full.seed == 42
    assert s_full.force_mode == "polished"


def test_store_get_creates_default() -> None:
    store = UserSettingsStore()
    s = store.get(99)
    assert s.user_id == 99
    assert s.model == "flux1"


def test_store_set() -> None:
    store = UserSettingsStore()
    store.get(1)
    custom = UserSettings(user_id=1, model="flux2", steps=50, seed=42)
    store.set(custom)
    s = store.get(1)
    assert s.model == "flux2"
    assert s.steps == 50
    assert s.seed == 42


def test_store_update() -> None:
    store = UserSettingsStore()
    s = store.update(1, model="flux2", steps=35)
    assert s.model == "flux2"
    assert s.steps == 35
    # Other fields unchanged
    assert s.aspect == "1:1"
    assert s.seed is None


def test_store_update_invalid_key_raises() -> None:
    store = UserSettingsStore()
    import pytest
    with pytest.raises(ValueError, match="Unknown settings key"):
        store.update(1, nonexistent_field="x")


def test_store_separate_users() -> None:
    store = UserSettingsStore()
    store.update(1, model="flux2")
    store.update(2, model="flux1")
    assert store.get(1).model == "flux2"
    assert store.get(2).model == "flux1"
