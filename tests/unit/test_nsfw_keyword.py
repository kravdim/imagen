"""Tests for _looks_nsfw keyword gate.

Regression for Bug 1.5: substring 'sex' matched inside 'essex', 'sussex',
'middlesex', 'sexagenarian'. Same for 'nude' inside 'prude' / 'denude'.
Fix: word-boundary match (re.UNICODE) for both English and Russian keywords.
"""

from __future__ import annotations

import pytest

from imagen.bot.handlers import _NSFW_KEYWORDS, _looks_nsfw


@pytest.mark.parametrize(
    "prompt",
    [
        "A photo from Essex countryside",
        "Middlesex county map",
        "Sussex by the sea",
        "A sexagenarian professor at the lectern",
        "A prude priest in the church",
        "Please denude this tree of its leaves",
        "Essex is a county in England",
    ],
)
def test_does_not_flag_substring_false_positives(prompt: str) -> None:
    """Prompts containing NSFW keywords as SUBSTRINGS of other words must
    NOT be flagged as NSFW (word-boundary match)."""
    assert _looks_nsfw(prompt) is False, (
        f"False positive on clean prompt: {prompt!r}"
    )


@pytest.mark.parametrize(
    "prompt",
    [
        "A nude woman in the forest",
        "Sex scene in the bedroom",
        "NSFW art style",
        "A naked man by the pool",
        "topless model on the beach",
        "bottomless dancer on stage",
        "Porn art illustration",
        "porno manga style",
        "голая женщина в лесу",
        "нюдс порно стиль",
        "секс сцена",
        "порно индустрия",
        "SeX in the city",  # case-insensitive
    ],
)
def test_flags_actual_nsfw(prompt: str) -> None:
    """Prompts containing actual NSFW keywords as WORDS must be flagged."""
    assert _looks_nsfw(prompt) is True, (
        f"False negative on NSFW prompt: {prompt!r}"
    )


def test_empty_prompt_returns_false() -> None:
    assert _looks_nsfw("") is False


def test_clean_prompt_returns_false() -> None:
    assert _looks_nsfw("A cat sitting on a fence in the morning sun") is False


def test_keywords_set_not_empty() -> None:
    """Sanity check: keyword set has both English and Russian entries."""
    assert len(_NSFW_KEYWORDS) > 0
    # At least one English and one Russian
    has_en = any(ord(c) < 128 for kw in _NSFW_KEYWORDS for c in kw)
    has_ru = any(ord(c) >= 128 for kw in _NSFW_KEYWORDS for c in kw)
    assert has_en and has_ru
