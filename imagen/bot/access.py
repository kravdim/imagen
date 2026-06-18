"""Whitelist and admin access checks.

In MVP we use a hardcoded whitelist (2-5 trusted Telegram user IDs from .env).
This module provides helpers used by handlers and middleware.
"""

from __future__ import annotations

import logging

from imagen.config import settings

logger = logging.getLogger(__name__)


def is_whitelisted(user_id: int) -> bool:
    """True if user is in the whitelist (or whitelist is empty = open access).

    With empty whitelist we default to OPEN access for dev convenience.
    In production, the deployer must set IMAGEN_WHITELIST_RAW to a list of IDs.
    """
    whitelist = settings.whitelist
    if not whitelist:
        # Dev mode: allow all. Log a warning once per process via module import.
        return True
    return user_id in whitelist


def is_admin(user_id: int) -> bool:
    """True if user is the admin (telegram_admin_id from .env)."""
    admin = settings.telegram_admin_id
    if admin == 0:
        return False
    return user_id == admin


def get_whitelist_status() -> str:
    """Human-readable whitelist status for /start and /help."""
    whitelist = settings.whitelist
    if not whitelist:
        return "🔓 <b>Режим:</b> открытый (whitelist пуст, все могут пользоваться)"
    return (
        f"🔒 <b>Режим:</b> whitelist ({len(whitelist)} пользователей)"
    )
