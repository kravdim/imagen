"""Whitelist and admin access checks.

In MVP we use a hardcoded whitelist (2-5 trusted Telegram user IDs from .env).
This module provides helpers used by handlers and middleware.
"""

from __future__ import annotations

import logging

from imagen.config import settings

logger = logging.getLogger(__name__)


# Tracks whether we've already warned about an empty whitelist (one warning
# per process is enough — otherwise we'd flood logs on every blocked request).
_empty_whitelist_warned: bool = False


def is_whitelisted(user_id: int) -> bool:
    """True if user is in the whitelist.

    With empty whitelist we default to OPEN access for dev convenience and
    log a loud WARNING on first call. In production, the deployer MUST set
    ``IMAGEN_WHITELIST_RAW`` to a list of IDs.

    For a hard-fail (deny-all when whitelist is empty), set
    ``IMAGEN_DENY_ON_EMPTY_WHITELIST=true`` in .env.
    """
    global _empty_whitelist_warned
    whitelist = settings.whitelist
    if not whitelist:
        if settings.deny_on_empty_whitelist:
            # Hardened production mode: empty whitelist = nobody gets in.
            # Use this when shipping the bot to a public network.
            if not _empty_whitelist_warned:
                logger.warning(
                    "SECURITY: IMAGEN_WHITELIST_RAW is empty and "
                    "IMAGEN_DENY_ON_EMPTY_WHITELIST=true — all access denied."
                )
                _empty_whitelist_warned = True
            return False
        if not _empty_whitelist_warned:
            logger.warning(
                "SECURITY: IMAGEN_WHITELIST_RAW is empty — bot is OPEN to all "
                "users. Set IMAGEN_WHITELIST_RAW (or enable "
                "IMAGEN_DENY_ON_EMPTY_WHITELIST) before shipping."
            )
            _empty_whitelist_warned = True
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
        if settings.deny_on_empty_whitelist:
            return "🔒 <b>Режим:</b> ЗАКРЫТ (whitelist пуст, deny-on-empty)"
        return "🔓 <b>Режим:</b> открытый (whitelist пуст, все могут пользоваться)"
    return (
        f"🔒 <b>Режим:</b> whitelist ({len(whitelist)} пользователей)"
    )
