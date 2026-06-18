"""Tests for prompt polishing service."""

from __future__ import annotations

import pytest

from imagen.config import settings
from imagen.services.ollama import OllamaError
from imagen.services.polisher import (
    PromptPolisher,
    _word_count,
    should_polish,
)

# === Decision logic (should_polish) ===

def test_should_polish_short_prompt() -> None:
    """Less than threshold chars → polish."""
    assert should_polish("кот") is True
    assert should_polish("a cat") is True
    assert should_polish("a red car") is True  # 9 chars but 3 words


def test_should_polish_long_prompt() -> None:
    """Detailed prompt → verbatim."""
    long = (
        "a fluffy tabby cat sitting on a red tile roof at sunset, "
        "soft golden hour light, shot on 35mm film, shallow depth of field, "
        "warm color palette"
    )
    assert should_polish(long) is False


def test_should_polish_threshold_chars(monkeypatch) -> None:
    """Custom char threshold is respected."""
    monkeypatch.setattr(settings, "polish_short_threshold_chars", 100)
    # 50 chars — below new threshold
    assert should_polish("a " * 25) is True  # 50 chars, 50 words
    # But also below word threshold (5) — let me set word threshold high
    monkeypatch.setattr(settings, "polish_short_threshold_words", 1)
    # Now only char check matters
    assert should_polish("a " * 25) is True  # 50 chars < 100
    assert should_polish("a " * 60) is False  # 120 chars >= 100


def test_should_polish_threshold_words(monkeypatch) -> None:
    """Custom word threshold is respected."""
    # Disable char check by setting low char threshold (so any prompt passes)
    monkeypatch.setattr(settings, "polish_short_threshold_chars", 0)
    monkeypatch.setattr(settings, "polish_short_threshold_words", 10)
    # 5 words — below word threshold → polish
    short_by_words = " ".join(["w" + str(i) for i in range(5)])
    assert should_polish(short_by_words) is True
    # 12 words — above word threshold → verbatim
    long_by_words = " ".join(["w" + str(i) for i in range(12)])
    assert should_polish(long_by_words) is False


def test_should_polish_disabled(monkeypatch) -> None:
    """When polish_enabled is False, always verbatim."""
    monkeypatch.setattr(settings, "polish_enabled", False)
    assert should_polish("a") is False
    assert should_polish("x") is False


def test_word_count_basic() -> None:
    assert _word_count("") == 0
    assert _word_count("hello") == 1
    assert _word_count("hello world") == 2
    assert _word_count("  hello   world  ") == 2
    assert _word_count("one\ntwo\tthree") == 3


# === PromptPolisher ===

class _FakeOllamaClient:
    """Fake async context manager for OllamaClient.

    Mimics the real client interface (`async with` + `generate()`).
    """

    def __init__(self, response: str | Exception, **kwargs) -> None:
        self._response = response
        self._kwargs = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def generate(self, **kwargs):
        if isinstance(self._response, Exception):
            raise self._response
        # Match real OllamaClient.generate() behavior: strip whitespace
        return self._response.strip() if isinstance(self._response, str) else self._response


def _factory(response: str | Exception):
    """Returns a callable that produces a _FakeOllamaClient."""
    def factory(**kwargs):
        return _FakeOllamaClient(response, **kwargs)
    return factory


@pytest.mark.asyncio
async def test_polish_verbatim_when_detailed() -> None:
    """Detailed prompts skip Ollama entirely."""
    polisher = PromptPolisher(ollama_client_factory=_factory("should not be called"))
    long = "a fluffy tabby cat on a red tile roof at sunset with golden light, very detailed"
    result = await polisher.polish(long)
    assert result.mode == "verbatim"
    assert result.was_polished is False
    assert result.raw == long
    assert result.final == long


@pytest.mark.asyncio
async def test_polish_calls_ollama_for_short() -> None:
    """Short prompts get enhanced via Ollama."""
    factory = _factory("a fluffy tabby cat sitting on a warm red tile roof, golden hour lighting, shot on 35mm film")
    polisher = PromptPolisher(ollama_client_factory=factory)
    result = await polisher.polish("кот на крыше")
    assert result.mode == "polished"
    assert result.was_polished is True
    assert result.raw == "кот на крыше"
    assert "tabby cat" in result.final
    assert result.final != result.raw


@pytest.mark.asyncio
async def test_polish_falls_back_to_verbatim_on_ollama_error() -> None:
    """If Ollama is down, we use verbatim rather than failing the request."""
    factory = _factory(OllamaError("connection refused"))
    polisher = PromptPolisher(ollama_client_factory=factory)
    result = await polisher.polish("a")
    assert result.mode == "verbatim"
    assert result.was_polished is False
    assert result.raw == result.final == "a"


@pytest.mark.asyncio
async def test_polish_falls_back_on_empty_enhancement() -> None:
    """If Ollama returns empty/short text, use verbatim."""
    factory = _factory("")
    polisher = PromptPolisher(ollama_client_factory=factory)
    result = await polisher.polish("a")
    assert result.mode == "verbatim"
    assert result.was_polished is False


@pytest.mark.asyncio
async def test_polish_falls_back_on_short_enhancement() -> None:
    """Enhancement < 5 chars is considered failure."""
    factory = _factory("ab")
    polisher = PromptPolisher(ollama_client_factory=factory)
    result = await polisher.polish("a")
    assert result.mode == "verbatim"


@pytest.mark.asyncio
async def test_polish_falls_back_on_unexpected_exception() -> None:
    """If something weird happens, we still don't fail."""
    def factory(**kwargs):
        class Bad:
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return None
            async def generate(self, **kw): raise RuntimeError("oops")
        return Bad()
    polisher = PromptPolisher(ollama_client_factory=factory)
    result = await polisher.polish("a")
    assert result.mode == "verbatim"
    assert result.was_polished is False


@pytest.mark.asyncio
async def test_polish_strips_response() -> None:
    """Ollama response should be stripped of leading/trailing whitespace."""
    factory = _factory("  a polished prompt with details  \n\n")
    polisher = PromptPolisher(ollama_client_factory=factory)
    result = await polisher.polish("a")
    assert result.final == "a polished prompt with details"


# === Force mode (Stage 7) ===

@pytest.mark.asyncio
async def test_polish_force_verbatim_skips_ollama() -> None:
    """force_mode='verbatim' never calls Ollama, even for short prompts."""
    factory = _factory("SHOULD NOT BE CALLED")
    polisher = PromptPolisher(ollama_client_factory=factory)
    # Short prompt that would normally be polished
    result = await polisher.polish("cat", force_mode="verbatim")
    assert result.mode == "verbatim"
    assert result.was_polished is False
    assert result.raw == result.final == "cat"


@pytest.mark.asyncio
async def test_polish_force_verbatim_ignores_ollama_error() -> None:
    """force_mode='verbatim' works even if Ollama is broken."""
    factory = _factory(OllamaError("down"))
    polisher = PromptPolisher(ollama_client_factory=factory)
    result = await polisher.polish("anything", force_mode="verbatim")
    assert result.mode == "verbatim"


@pytest.mark.asyncio
async def test_polish_force_polished_always_calls_ollama() -> None:
    """force_mode='polished' calls Ollama even for detailed prompts."""
    factory = _factory("enhanced version of the prompt")
    polisher = PromptPolisher(ollama_client_factory=factory)
    long = (
        "a fluffy tabby cat sitting on a red tile roof at sunset, "
        "soft golden hour light, shot on 35mm film, shallow depth of field"
    )
    result = await polisher.polish(long, force_mode="polished")
    assert result.mode == "polished"
    assert result.was_polished is True
    assert result.final == "enhanced version of the prompt"


@pytest.mark.asyncio
async def test_polish_force_polished_ollama_error_falls_back() -> None:
    """force_mode='polished' still falls back gracefully if Ollama fails."""
    factory = _factory(OllamaError("refused"))
    polisher = PromptPolisher(ollama_client_factory=factory)
    result = await polisher.polish("anything detailed", force_mode="polished")
    # We never fail the request — fall back to verbatim
    assert result.mode == "verbatim"
    assert result.was_polished is False


@pytest.mark.asyncio
async def test_polish_force_none_uses_heuristic() -> None:
    """force_mode=None (default) uses should_polish() heuristic."""
    # Short prompt → would normally polish
    factory = _factory("enhanced")
    polisher = PromptPolisher(ollama_client_factory=factory)
    result = await polisher.polish("a", force_mode=None)
    assert result.mode == "polished"

    # Long prompt → would normally skip
    factory2 = _factory("ignored")
    polisher2 = PromptPolisher(ollama_client_factory=factory2)
    long = "a fluffy tabby cat sitting on a red tile roof at sunset, " * 5
    result2 = await polisher2.polish(long, force_mode=None)
    assert result2.mode == "verbatim"


@pytest.mark.asyncio
async def test_polish_force_invalid_value_falls_back() -> None:
    """Unknown force_mode values are ignored — heuristic decides."""
    factory = _factory("enhanced")
    polisher = PromptPolisher(ollama_client_factory=factory)
    # 'auto' is not 'verbatim' or 'polished' — should not short-circuit
    result = await polisher.polish("a", force_mode="auto")
    # Heuristic kicks in: short → polish
    assert result.mode == "polished"


# === Live integration test (manual, off by default) ===

# To run against real Ollama:
#   1. Ensure Ollama is running: ollama serve
#   2. Ensure model is pulled: ollama pull qwen2.5:7b-instruct-q6_K
#   3. Run: uv run pytest tests/unit/test_polisher.py -k real_ollama -v
# (Uncomment the test below and remove this comment block to enable.)

# @pytest.mark.asyncio
# async def test_real_ollama_integration() -> None:
#     """Smoke test against actual Ollama."""
#     polisher = PromptPolisher()  # use real client
#     result = await polisher.polish("кот на крыше")
#     assert result.mode in ("polished", "verbatim")
#     if result.was_polished:
#         assert len(result.final) > 5
#         print(f"Enhanced: {result.final}")
