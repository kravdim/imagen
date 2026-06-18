"""Error categorization for user-friendly bot messages.

Translates low-level exceptions / error strings from orchestrator into
short, actionable Telegram messages with appropriate emoji.
"""

from __future__ import annotations

from imagen.comfyui.exceptions import (
    ComfyUIBadRequest,
    ComfyUIConnectionError,
    ComfyUIError,
    ComfyUIHTTPError,
    ComfyUIRetryExhausted,
    ComfyUIServerError,
    ComfyUITimeoutError,
)


def categorize_error(error: str | Exception) -> tuple[str, str]:
    """Map an error to (emoji, friendly_text).

    Args:
        error: Either an Exception instance or an error string (e.g. from
            GenerationOutcome.error, or a generic message).

    Returns:
        Tuple of (emoji, friendly_text). Defaults to (😔, "Внутренняя ошибка")
        for unknown errors.
    """
    if isinstance(error, Exception):
        return _categorize_exception(error)

    # String error — try to match by substring
    err_lower = str(error).lower()
    if (
        "timeout" in err_lower
        or "timed out" in err_lower
        or "таймаут" in err_lower
    ):
        return "⏰", "ComfyUI не успел сгенерировать. Попробуй меньше шагов или повтори."
    if "connection" in err_lower or "connect" in err_lower or "недоступен" in err_lower:
        return "🔌", "ComfyUI недоступен. Проверь, что сервер запущен."
    if "rate limit" in err_lower or "слишком много" in err_lower:
        return "⏳", "Слишком много запросов. Подожди немного."
    if "bad request" in err_lower or "invalid" in err_lower:
        return "⚠️", "Некорректный запрос. Попробуй упростить промпт."
    if "server error" in err_lower or "500" in err_lower:
        return "💥", "Ошибка на стороне ComfyUI. Попробуй ещё раз."
    if "rate limit exceeded" in err_lower or "rate_limit" in err_lower:
        return "⏳", "Лимит запросов исчерпан. Подожди."
    return "😔", "Внутренняя ошибка. Попробуй ещё раз."


def _categorize_exception(exc: Exception) -> tuple[str, str]:
    """Categorize by exception type (preferred)."""
    if isinstance(exc, ComfyUITimeoutError):
        return "⏰", "ComfyUI не успел сгенерировать. Попробуй меньше шагов или повтори."
    if isinstance(exc, ComfyUIConnectionError):
        return "🔌", "ComfyUI недоступен. Проверь, что сервер запущен."
    if isinstance(exc, ComfyUIBadRequest):
        return "⚠️", "Некорректный запрос к ComfyUI. Попробуй упростить промпт."
    if isinstance(exc, ComfyUIServerError):
        return "💥", "Ошибка на стороне ComfyUI. Попробуй ещё раз."
    if isinstance(exc, ComfyUIRetryExhausted):
        return "🔁", "ComfyUI не отвечает после нескольких попыток. Попробуй позже."
    if isinstance(exc, ComfyUIHTTPError):
        # Generic HTTP error — check status code if available
        status = getattr(exc, "status_code", None)
        if status is not None and 400 <= status < 500:
            return "⚠️", f"ComfyUI отклонил запрос ({status}). Проверь промпт."
        if status is not None and status >= 500:
            return "💥", f"ComfyUI вернул {status}. Попробуй ещё раз."
        return "🌐", "Сетевая ошибка при обращении к ComfyUI."
    if isinstance(exc, ComfyUIError):
        return "😔", "Ошибка ComfyUI. Попробуй ещё раз."
    return "😔", "Внутренняя ошибка. Попробуй ещё раз."
