"""Промпт-санитизация и aspect ratio.

См. SPEC.md п.8.3 (безопасная подстановка) и п.8.2.3 (таблица разрешений).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from typing import Literal

# === Aspect ratio table (из SPEC п.8.2.3) ===
# Размеры кратны 16, не превышают ~1.5 MP

_ASPECT_TABLE: dict[str, tuple[int, int]] = {
    "1:1": (1024, 1024),
    "3:4": (896, 1152),
    "4:3": (1152, 896),
    "9:16": (768, 1344),
    "16:9": (1344, 768),
}

AspectRatio = Literal["1:1", "3:4", "4:3", "9:16", "16:9"]


@dataclass(frozen=True)
class Resolution:
    """Ширина x высота в пикселях."""

    width: int
    height: int

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError(f"Invalid resolution: {self.width}x{self.height}")
        # Кратность 16 — требование большинства UNet-ов
        if self.width % 16 != 0 or self.height % 16 != 0:
            raise ValueError(
                f"Resolution must be divisible by 16: {self.width}x{self.height}"
            )


def get_resolution(aspect: str) -> Resolution:
    """Получить Resolution по aspect ratio (например '1:1', '9:16')."""
    if aspect not in _ASPECT_TABLE:
        raise ValueError(
            f"Unknown aspect ratio: {aspect!r}. "
            f"Allowed: {', '.join(_ASPECT_TABLE.keys())}"
        )
    w, h = _ASPECT_TABLE[aspect]
    return Resolution(width=w, height=h)


def list_aspects() -> list[str]:
    """Список всех доступных aspect ratios."""
    return list(_ASPECT_TABLE.keys())


# === Промпт-санитизация ===

# Управляющие символы кроме \n, \r, \t
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]")


def sanitize_prompt(prompt: str, max_length: int = 2000) -> str:
    """Очистить и подготовить промпт для подстановки в JSON workflow.

    Делает:
    1. Удаляет управляющие символы (кроме \\n, \\r, \\t)
    2. Обрезает до max_length символов
    3. Trim whitespace
    4. Возвращает строку, безопасную для подстановки через json.dumps()
    """
    if not prompt:
        return ""
    # Удаляем управляющие символы (NULL, ESC, etc) — они ломают JSON и UI
    cleaned = _CONTROL_CHARS_RE.sub("", prompt)
    # Ограничиваем длину
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length]
    return cleaned.strip()


def json_escape(text: str) -> str:
    """JSON-экранирование строки (использует json.dumps для безопасности)."""
    return json.dumps(text, ensure_ascii=False)


# === Имя файла для сохранения ===


def make_filename_prefix(
    telegram_id: int, prompt: str, *, max_len: int = 60
) -> str:
    """Сгенерировать префикс имени файла для ComfyUI SaveImage.

    Формат: imagen/{telegram_id}/{timestamp}_{prompt_hash}
    Пример: imagen/155270571/20260614_103812_a3f7d2
    """
    ts = time.strftime("%Y%m%d_%H%M%S")
    # Берём первые 8 символов sha256 промпта (стабильный, уникальный)
    prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:8]
    return f"imagen/{telegram_id}/{ts}_{prompt_hash}"


def parse_output_filename(prefix: str, images: list[dict]) -> str | None:
    """Из ответа ComfyUI вытащить filename первого сгенерированного изображения.

    Args:
        prefix: filename_prefix, переданный в SaveImage.
        images: список словарей с ключами 'filename', 'subfolder', 'type' из выхода ComfyUI.

    Returns:
        Полный filename (с подпапкой) или None если images пустой.
    """
    if not images:
        return None
    first = images[0]
    filename = first.get("filename", "")
    subfolder = first.get("subfolder", "")
    if subfolder:
        return f"{subfolder}/{filename}"
    return filename
