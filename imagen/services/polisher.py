"""Prompt polishing service.

Decides whether to enhance a user's raw prompt via an LLM (Ollama) before
sending it to the image generation pipeline. Two modes:

- verbatim: pass user prompt as-is (good for detailed, well-crafted prompts)
- polished: ask LLM to add style, lighting, composition details

The decision is automatic based on prompt length/word count, but can be
overridden by the user via /verbatim or /polish commands (TODO: etapa 7).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from imagen.config import settings
from imagen.services.ollama import OllamaClient, OllamaError

logger = logging.getLogger(__name__)


# === Public types ===

@dataclass(frozen=True)
class PolishedPrompt:
    """Result of prompt polishing."""

    raw: str
    final: str
    mode: str  # 'verbatim' | 'polished'
    """How the final prompt was produced:
    - 'verbatim': raw was used as-is
    - 'polished': LLM enhanced the raw prompt
    """
    was_polished: bool
    """Convenience: True if mode == 'polished'."""


# === Decision logic ===

def _word_count(text: str) -> int:
    """Count words (whitespace-separated tokens)."""
    return len([w for w in re.split(r"\s+", text.strip()) if w])


_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")


def has_cyrillic(text: str) -> bool:
    """True if text contains any Cyrillic (Russian, Ukrainian, etc.) characters.

    Flux.1 is trained primarily on English, so non-Latin scripts (Cyrillic,
    CJK, Arabic) need to be translated before generation. We treat any
    Cyrillic presence as a strong signal to polish.
    """
    return bool(_CYRILLIC_RE.search(text))


def should_polish(raw_prompt: str) -> bool:
    """Heuristic: should we enhance this prompt via LLM?

    Returns True in any of these cases:
    - The prompt contains Cyrillic (Russian, Ukrainian, etc.) — Flux.1
      is trained on English, so non-Latin scripts need translation.
    - The prompt is "too short" to produce a good image directly:
      fewer than `polish_short_threshold_chars` characters, OR
      fewer than `polish_short_threshold_words` words.

    The intuition:
    - "кот на крыше" (12 chars, 3 words) is too thin AND in Russian.
    - "Нарисуй ежика в осеннем лесу..." (50+ chars) is in Russian — even
      though it's detailed in word count, Flux won't understand "ежик".
    - "a fluffy tabby cat sitting on a red tile roof at sunset" (long,
      English) doesn't need enhancement.
    """
    if not settings.polish_enabled:
        return False
    if has_cyrillic(raw_prompt):
        return True
    char_count = len(raw_prompt)
    if char_count < settings.polish_short_threshold_chars:
        return True
    word_count = _word_count(raw_prompt)
    if word_count < settings.polish_short_threshold_words:
        return True
    return False


# === System prompts ===

SYSTEM_PROMPT_ENHANCE = (
    "You are an expert prompt engineer for Flux image generation. "
    "Your job is to enhance a brief user idea into a rich, concrete image prompt.\n\n"
    "Rules:\n"
    "1. Output ONLY the enhanced prompt, no preamble, no explanation, no quotes.\n"
    "2. Add 3-7 specific details: subject, style, lighting, composition, mood, camera.\n"
    "3. Keep it under 80 words.\n"
    "4. If the user prompt is in Russian, output in English (Flux is trained on English).\n"
    "5. Preserve the user's intent — do not change the subject or add things they didn't ask for.\n"
    "6. Avoid banned words: 'distinct', 'stark', 'vibrant', 'striking', 'dramatic', 'luminous', "
    "'intricate', 'bold', 'imposing', 'dynamic', 'prominent'.\n"
    "7. Use concrete nouns and verbs, not abstract adjectives."
)

USER_PROMPT_TEMPLATE = (
    "Enhance this short user prompt into a rich image generation prompt:\n\n"
    "USER PROMPT: {prompt}\n\n"
    "Enhanced prompt:"
)


# === Service ===

class PromptPolisher:
    """Service that takes raw prompts and returns polished ones.

    Stateless — safe to use as a singleton. The OllamaClient is created
    per-call (or injected) to keep the lifecycle clean.
    """

    def __init__(
        self,
        ollama_client_factory=None,
    ) -> None:
        """Args:
            ollama_client_factory: optional callable (base_url, timeout) -> AsyncContextManager[OllamaClient].
                Defaults to OllamaClient (used for production; tests can inject mocks).
        """
        self._client_factory = ollama_client_factory or OllamaClient

    async def polish(
        self,
        raw_prompt: str,
        *,
        force_mode: str | None = None,
    ) -> PolishedPrompt:
        """Decide mode and produce a PolishedPrompt.

        Args:
            raw_prompt: User's original prompt.
            force_mode: Optional override for mode decision:
                - None: auto (default) — use should_polish() heuristic
                - 'verbatim': never enhance, always use raw_prompt as-is
                - 'polished': always enhance via Ollama (skip heuristic)

        Behavior:
            - If mode is 'verbatim' OR Ollama is unavailable, falls back to verbatim
              with a logged warning. We never fail the request because of polishing.
        """
        # Force verbatim: short-circuit
        if force_mode == "verbatim":
            logger.debug("polish: forced verbatim")
            return PolishedPrompt(
                raw=raw_prompt,
                final=raw_prompt,
                mode="verbatim",
                was_polished=False,
            )

        # Decide whether to enhance: force, or heuristic
        if force_mode == "polished":
            should_enhance = True
            logger.debug("polish: forced polished")
        else:
            should_enhance = should_polish(raw_prompt)
            if not should_enhance:
                logger.debug("polish: verbatim (prompt is detailed enough)")

        if not should_enhance:
            return PolishedPrompt(
                raw=raw_prompt,
                final=raw_prompt,
                mode="verbatim",
                was_polished=False,
            )

        # Try to enhance via Ollama
        try:
            enhanced = await self._enhance_with_ollama(raw_prompt)
        except OllamaError as e:
            logger.warning(
                "polish: ollama unavailable, falling back to verbatim: %s", e
            )
            return PolishedPrompt(
                raw=raw_prompt,
                final=raw_prompt,
                mode="verbatim",
                was_polished=False,
            )
        except Exception:
            logger.exception("polish: unexpected error during enhancement")
            return PolishedPrompt(
                raw=raw_prompt,
                final=raw_prompt,
                mode="verbatim",
                was_polished=False,
            )

        # Sanity check on the enhanced prompt
        if not enhanced or len(enhanced) < 5:
            logger.warning("polish: empty/too-short enhancement, using verbatim")
            return PolishedPrompt(
                raw=raw_prompt,
                final=raw_prompt,
                mode="verbatim",
                was_polished=False,
            )

        logger.info(
            "polish: enhanced %d chars -> %d chars",
            len(raw_prompt),
            len(enhanced),
        )
        return PolishedPrompt(
            raw=raw_prompt,
            final=enhanced,
            mode="polished",
            was_polished=True,
        )

    async def _enhance_with_ollama(self, raw_prompt: str) -> str:
        """Call Ollama and return the enhanced prompt text."""
        async with self._client_factory(
            base_url=settings.ollama_base_url,
            timeout_sec=settings.ollama_timeout_sec,
        ) as client:
            user_msg = USER_PROMPT_TEMPLATE.format(prompt=raw_prompt)
            response = await client.generate(
                model=settings.ollama_model,
                prompt=user_msg,
                system=SYSTEM_PROMPT_ENHANCE,
                max_tokens=settings.ollama_max_tokens,
                temperature=0.7,
            )
            return response
