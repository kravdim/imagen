"""Unit tests for error categorization utility."""

from __future__ import annotations

import pytest

from imagen.comfyui.exceptions import (
    ComfyUIBadRequest,
    ComfyUIConnectionError,
    ComfyUIHTTPError,
    ComfyUIRetryExhausted,
    ComfyUIServerError,
    ComfyUITimeoutError,
)
from imagen.utils.errors import categorize_error


class TestCategorizeException:
    """Test categorization by exception type (preferred path)."""

    def test_timeout(self) -> None:
        emoji, text = categorize_error(ComfyUITimeoutError("waited too long", prompt_id="x", waited_sec=120.0))
        assert emoji == "⏰"
        assert "не успел" in text.lower() or "таймаут" in text.lower()

    def test_connection(self) -> None:
        emoji, text = categorize_error(ComfyUIConnectionError("refused"))
        assert emoji == "🔌"
        assert "недоступен" in text.lower() or "сервер" in text.lower()

    def test_bad_request(self) -> None:
        emoji, text = categorize_error(ComfyUIBadRequest("invalid model", status_code=400))
        assert emoji == "⚠️"
        assert "некорректный" in text.lower() or "промпт" in text.lower()

    def test_server_error(self) -> None:
        emoji, text = categorize_error(ComfyUIServerError("crashed", status_code=500))
        assert emoji == "💥"
        assert "comfyui" in text.lower() or "ошибка" in text.lower()

    def test_retry_exhausted(self) -> None:
        emoji, text = categorize_error(ComfyUIRetryExhausted("gave up"))
        assert emoji == "🔁"
        assert "попыт" in text.lower() or "позже" in text.lower()

    def test_http_4xx(self) -> None:
        # Generic HTTP error with 4xx
        err = ComfyUIHTTPError("bad", status_code=404)
        emoji, text = categorize_error(err)
        assert emoji == "⚠️"

    def test_http_5xx(self) -> None:
        err = ComfyUIHTTPError("oops", status_code=503)
        emoji, text = categorize_error(err)
        assert emoji == "💥"

    def test_http_unknown_status(self) -> None:
        # HTTP error with no meaningful status code (treat as network)
        emoji, text = categorize_error(ComfyUIHTTPError("weird", status_code=0))
        assert emoji == "🌐"
        assert "сет" in text.lower() or "comfyui" in text.lower()

    def test_generic_comfyui_error(self) -> None:
        from imagen.comfyui.exceptions import ComfyUIError

        emoji, text = categorize_error(ComfyUIError("misc"))
        assert emoji == "😔"

    def test_unknown_exception(self) -> None:
        emoji, text = categorize_error(ValueError("random"))
        assert emoji == "😔"
        assert "ошибка" in text.lower()


class TestCategorizeString:
    """Test categorization by string matching (fallback)."""

    def test_timeout_keyword(self) -> None:
        emoji, text = categorize_error("Generation timed out after 120s")
        assert emoji == "⏰"

    def test_timeout_russian(self) -> None:
        emoji, text = categorize_error("Таймаут генерации")
        assert emoji == "⏰"

    def test_connection_keyword(self) -> None:
        emoji, text = categorize_error("Connection refused")
        assert emoji == "🔌"

    def test_connection_russian(self) -> None:
        emoji, text = categorize_error("ComfyUI недоступен")
        assert emoji == "🔌"

    def test_rate_limit(self) -> None:
        emoji, text = categorize_error("Слишком много запросов в час")
        assert emoji == "⏳"

    def test_rate_limit_exceeded(self) -> None:
        emoji, text = categorize_error("Rate limit exceeded")
        assert emoji == "⏳"

    def test_bad_request(self) -> None:
        emoji, text = categorize_error("Bad request: invalid workflow")
        assert emoji == "⚠️"

    def test_server_error_500(self) -> None:
        emoji, text = categorize_error("Server error 500")
        assert emoji == "💥"

    def test_unknown(self) -> None:
        emoji, text = categorize_error("Some random weird error")
        assert emoji == "😔"


class TestReturnsTuple:
    """Sanity: always returns (emoji, text) tuple."""

    @pytest.mark.parametrize(
        "error",
        [
            ComfyUITimeoutError("x", prompt_id="p", waited_sec=1.0),
            ComfyUIConnectionError("x"),
            "string error",
            ValueError("x"),
            Exception("x"),
        ],
    )
    def test_returns_two_strings(self, error: object) -> None:
        result = categorize_error(error)  # type: ignore[arg-type]
        assert isinstance(result, tuple)
        assert len(result) == 2
        emoji, text = result
        assert isinstance(emoji, str) and emoji
        assert isinstance(text, str) and text
