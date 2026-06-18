"""Исключения ComfyUI клиента.

Иерархия:
    ComfyUIError              — базовое
    ├── ComfyUIConnectionError — не удалось подключиться / network проблемы
    ├── ComfyUIHTTPError       — HTTP 4xx/5xx
    │   ├── ComfyUIBadRequest  — 400, битый workflow
    │   └── ComfyUIServerError — 500, проблема на стороне ComfyUI
    ├── ComfyUITimeoutError    — таймаут ожидания результата
    └── ComfyUIRetryExhausted  — все retry попытки исчерпаны
"""

from __future__ import annotations


class ComfyUIError(Exception):
    """Базовое исключение ComfyUI клиента."""

    def __init__(self, message: str, *, url: str | None = None, details: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.url = url
        self.details = details

    def __str__(self) -> str:
        parts = [self.message]
        if self.url:
            parts.append(f"url={self.url}")
        if self.details:
            parts.append(f"details={self.details}")
        return " | ".join(parts)


class ComfyUIConnectionError(ComfyUIError):
    """Не удалось подключиться к ComfyUI (connection refused, DNS fail, etc)."""


class ComfyUIHTTPError(ComfyUIError):
    """ComfyUI вернул HTTP 4xx/5xx."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        url: str | None = None,
        body: str | None = None,
    ) -> None:
        super().__init__(message, url=url, details=body)
        self.status_code = status_code


class ComfyUIBadRequest(ComfyUIHTTPError):
    """HTTP 400 — битый workflow, невалидные параметры."""


class ComfyUIServerError(ComfyUIHTTPError):
    """HTTP 500 — внутренняя ошибка ComfyUI (OOM, GPU fail, etc)."""


class ComfyUITimeoutError(ComfyUIError):
    """Timeout ожидания результата генерации."""

    def __init__(self, message: str, *, prompt_id: str, waited_sec: float) -> None:
        super().__init__(message, details=f"prompt_id={prompt_id}, waited={waited_sec:.1f}s")
        self.prompt_id = prompt_id
        self.waited_sec = waited_sec


class ComfyUIRetryExhausted(ComfyUIError):
    """Все retry-попытки исчерпаны."""
