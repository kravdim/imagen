"""Async client for the Ollama HTTP API.

Supports:
- /api/generate: simple text completion
- /api/tags: list installed models

The client is designed to be injected (so tests can mock it via respx).
The default base URL is configurable via Settings.ollama_base_url.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class OllamaError(Exception):
    """Base error for Ollama client."""


class OllamaConnectionError(OllamaError):
    """Could not reach Ollama server."""


class OllamaHTTPError(OllamaError):
    """Ollama returned a non-2xx status."""

    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status
        self.body = body


class OllamaResponseError(OllamaError):
    """Ollama returned unexpected data (e.g. model not found, malformed JSON)."""


class OllamaClient:
    """Async HTTP client for Ollama API.

    Usage:
        async with OllamaClient() as client:
            response = await client.generate(
                model="qwen2.5:7b-instruct-q6_K",
                prompt="Hello",
                system="You are a helpful assistant.",
            )
    """

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        timeout_sec: float = 30.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_sec
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> OllamaClient:
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._timeout,
        )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError(
                "OllamaClient used outside `async with` block. "
                "Use `async with OllamaClient() as client: ...`"
            )
        return self._client

    async def list_models(self) -> list[dict[str, Any]]:
        """Return list of installed models (raw Ollama response objects)."""
        client = self._ensure_client()
        try:
            r = await client.get("/api/tags")
        except httpx.ConnectError as e:
            raise OllamaConnectionError(f"Cannot reach Ollama at {self._base_url}: {e}") from e
        except httpx.TimeoutException as e:
            raise OllamaConnectionError(f"Ollama timed out: {e}") from e

        if r.status_code != 200:
            raise OllamaHTTPError(r.status_code, r.text)

        try:
            data = r.json()
        except Exception as e:
            raise OllamaResponseError(f"Ollama returned non-JSON: {r.text[:200]!r}") from e

        if not isinstance(data, dict):
            raise OllamaResponseError(f"Unexpected /api/tags response (not a dict): {data!r}")
        if "models" not in data:
            raise OllamaResponseError(f"Unexpected /api/tags response (missing 'models' field): {data!r}")
        models = data["models"]
        if not isinstance(models, list):
            raise OllamaResponseError(f"models field is not a list: {type(models).__name__}")
        return models

    async def generate(
        self,
        model: str,
        prompt: str,
        system: str | None = None,
        max_tokens: int = 256,
        temperature: float = 0.7,
    ) -> str:
        """Send a generation request to Ollama and return the response text.

        Args:
            model: Model name (e.g. "qwen2.5:7b-instruct-q6_K").
            prompt: User prompt.
            system: Optional system prompt.
            max_tokens: Max tokens in response (num_predict in Ollama API).
            temperature: Sampling temperature (0.0 = deterministic).

        Returns:
            The generated text (single string, not streamed).

        Raises:
            OllamaConnectionError: server unreachable.
            OllamaHTTPError: non-2xx response.
            OllamaResponseError: malformed response.
        """
        client = self._ensure_client()

        body: dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "stream": False,  # we want a single response
            "options": {
                "num_predict": max_tokens,
                "temperature": temperature,
            },
        }
        if system:
            body["system"] = system

        try:
            r = await client.post("/api/generate", json=body)
        except httpx.ConnectError as e:
            raise OllamaConnectionError(f"Cannot reach Ollama at {self._base_url}: {e}") from e
        except httpx.TimeoutException as e:
            raise OllamaConnectionError(f"Ollama timed out: {e}") from e

        if r.status_code != 200:
            raise OllamaHTTPError(r.status_code, r.text)

        try:
            data = r.json()
        except Exception as e:
            raise OllamaResponseError(f"Ollama returned non-JSON: {r.text[:200]!r}") from e

        if not isinstance(data, dict):
            raise OllamaResponseError(f"Ollama response is not a dict: {type(data).__name__}")

        # /api/generate returns {"response": "...", "done": true, ...}
        text = data.get("response")
        if not isinstance(text, str):
            raise OllamaResponseError(f"Ollama response missing 'response' field: {data!r}")

        return text.strip()
