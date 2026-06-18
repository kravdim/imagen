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
