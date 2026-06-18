"""Tests for access control (whitelist + admin)."""

from __future__ import annotations

from imagen.bot.access import is_admin, is_whitelisted


def test_admin_zero_disables_admin(monkeypatch) -> None:
    from imagen.config import settings
    monkeypatch.setattr(settings, "telegram_admin_id", 0)
    assert is_admin(123) is False


def test_admin_match(monkeypatch) -> None:
    from imagen.config import settings
    monkeypatch.setattr(settings, "telegram_admin_id", 155270571)
    assert is_admin(155270571) is True
    assert is_admin(123) is False


def test_whitelist_empty_allows_all(monkeypatch) -> None:
    from imagen.config import settings
    monkeypatch.setattr(settings, "whitelist_raw", "")
    assert is_whitelisted(123) is True
    assert is_whitelisted(999) is True


def test_whitelist_enforced(monkeypatch) -> None:
    from imagen.config import settings
    monkeypatch.setattr(settings, "whitelist_raw", "100, 200, 300")
    assert is_whitelisted(100) is True
    assert is_whitelisted(200) is True
    assert is_whitelisted(300) is True
    assert is_whitelisted(999) is False


def test_whitelist_ignores_invalid(monkeypatch) -> None:
    """Non-numeric entries are silently ignored."""
    from imagen.config import settings
    monkeypatch.setattr(settings, "whitelist_raw", "100, abc, 200")
    assert is_whitelisted(100) is True
    assert is_whitelisted(200) is True
    assert is_whitelisted(999) is False


def test_whitelist_denies_specific_known_user(monkeypatch) -> None:
    """The exact user_ids we care about: 155270571 (admin) in,
    12345 (random stranger) out."""
    from imagen.config import settings
    monkeypatch.setattr(settings, "whitelist_raw", "155270571")
    assert is_whitelisted(155270571) is True
    assert is_whitelisted(0) is False
    assert is_whitelisted(1) is False
    assert is_whitelisted(12345) is False
    assert is_whitelisted(999999999) is False


def test_deny_on_empty_whitelist_when_enabled(monkeypatch) -> None:
    """With IMAGEN_DENY_ON_EMPTY_WHITELIST=true and empty whitelist, ALL
    users (including admin) are denied. This is the fail-safe mode."""
    from imagen.config import settings
    monkeypatch.setattr(settings, "whitelist_raw", "")
    monkeypatch.setattr(settings, "deny_on_empty_whitelist", True)
    assert is_whitelisted(155270571) is False
    assert is_whitelisted(0) is False
    assert is_whitelisted(12345) is False


def test_deny_on_empty_whitelist_disabled_keeps_open(monkeypatch) -> None:
    """With IMAGEN_DENY_ON_EMPTY_WHITELIST=false and empty whitelist, all
    users are allowed (dev convenience preserved)."""
    from imagen.config import settings
    monkeypatch.setattr(settings, "whitelist_raw", "")
    monkeypatch.setattr(settings, "deny_on_empty_whitelist", False)
    assert is_whitelisted(155270571) is True
    assert is_whitelisted(12345) is True


def test_deny_on_empty_whitelist_does_not_affect_real_whitelist(monkeypatch) -> None:
    """When whitelist is non-empty, deny_on_empty flag is irrelevant — only
    membership matters."""
    from imagen.config import settings
    monkeypatch.setattr(settings, "whitelist_raw", "100")
    monkeypatch.setattr(settings, "deny_on_empty_whitelist", True)
    assert is_whitelisted(100) is True
    assert is_whitelisted(101) is False
