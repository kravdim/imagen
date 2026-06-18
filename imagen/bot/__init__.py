"""Telegram bot: aiogram Bot & Dispatcher setup, lifecycle.

The bot is a thin layer on top of aiogram 3.x:
- Bot instance (with parsed token from Settings)
- Dispatcher with our routers attached
- Throttling middleware (anti-spam)
- Workflow: start_polling in main entrypoint

This module is imported once at startup. Handlers live in imagen.bot.handlers.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from imagen.config import settings

logger = logging.getLogger(__name__)


class ThrottlingMiddleware(BaseMiddleware):
    """Sliding-window rate limiter per user.

    Allows `throttle_rate_burst` messages instantly, then `throttle_rate_limit`
    messages per second. Excess messages get a soft "slow down" reply and
    are NOT passed to handlers.

    State is in-memory (per dispatcher instance). For multi-process
    deployments we'd need Redis; for our single-process MVP this is enough.
    """

    def __init__(self, rate_limit: float, burst: int) -> None:
        self._rate = rate_limit  # messages per second
        self._burst = burst
        # user_id -> list[float] timestamps of recent messages
        self._user_history: dict[int, list[float]] = {}
        logger.info(
            "ThrottlingMiddleware: rate=%.2f msg/s, burst=%d",
            rate_limit,
            burst,
        )

    def _check(self, user_id: int) -> tuple[bool, float]:
        """Return (allowed, retry_after_seconds).

        retry_after is 0.0 when allowed.

        Algorithm: keep timestamps of all calls in the last `window` seconds.
        Within that window, the count must not exceed the limit. The "limit"
        is interpreted as: at most `burst` calls in any sliding 1-second
        window (matches the rate=msg/s expectation for the simple case
        burst=rate). For more sophisticated limiting we'd switch to a
        token-bucket.
        """
        import time

        now = time.monotonic()
        window = 1.0
        history = self._user_history.setdefault(user_id, [])

        # When the configured rate matches burst, treat it as a sliding
        # window of `burst` calls per second.
        limit = max(self._burst, int(self._rate))

        # Drop expired entries
        cutoff = now - window
        history[:] = [t for t in history if t > cutoff]

        if len(history) < limit:
            history.append(now)
            return True, 0.0

        # Limit hit: must wait until the oldest entry leaves the window
        oldest = history[0]
        retry_after = max(0.05, oldest + window - now)
        return False, retry_after

    async def __call__(
        self,
        handler: Callable[[Any, dict[str, Any]], Awaitable[Any]],
        event: Any,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)

        allowed, retry_after = self._check(user.id)
        if not allowed:
            logger.debug("Throttled user %d (retry_after=%.2fs)", user.id, retry_after)
            # Try to send a soft "slow down" notice. We avoid raising if
            # the platform doesn't support answer() (e.g. test stubs).
            target = getattr(event, "message", None) or event
            answer = getattr(target, "answer", None)
            if callable(answer):
                try:
                    await answer(
                        f"⏳ Слишком часто. Подожди {retry_after:.1f}с.",
                    )
                except Exception:
                    logger.exception("Failed to send throttling notice")
            return None  # do not call handler

        return await handler(event, data)


def create_bot() -> Bot:
    """Create aiogram Bot instance."""
    if not settings.telegram_bot_token:
        raise ValueError(
            "IMAGEN_TELEGRAM_BOT_TOKEN is not set. "
            "Set it in .env or as environment variable."
        )
    return Bot(
        token=settings.telegram_bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def create_dispatcher() -> Dispatcher:
    """Create Dispatcher with all middleware and routers attached."""
    dp = Dispatcher()

    # Register throttling middleware on the outer level (affects all updates)
    dp.message.middleware(
        ThrottlingMiddleware(
            rate_limit=settings.throttle_rate_limit,
            burst=settings.throttle_rate_burst,
        )
    )
    dp.callback_query.middleware(
        ThrottlingMiddleware(
            rate_limit=settings.throttle_rate_limit,
            burst=settings.throttle_rate_burst,
        )
    )

    # Routers are registered in main.py at startup
    return dp
