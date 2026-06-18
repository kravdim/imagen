"""Конфигурация приложения, загружаемая из .env.

Все настройки имеют префикс IMAGEN_ в переменных окружения.
См. SPEC.md п.6.3 и п.11 для описания полей.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _expand_path(value: Path | str) -> Path:
    """Expand ~ и привести к абсолютному пути."""
    return Path(value).expanduser().resolve()


class Settings(BaseSettings):
    """Конфигурация imagen-бота."""

    # === Telegram ===
    telegram_bot_token: str = ""
    """Bot token от @BotFather. ОБЯЗАТЕЛЬНО заполнить в .env перед запуском бота."""

    telegram_admin_id: int = 0
    """Telegram user ID админа (для /add_user, /stats)."""

    use_webhook: bool = False
    """Использовать webhook вместо polling. MVP: false (polling)."""

    # === ComfyUI ===
    comfyui_base_url: str = "http://192.168.78.100:8188"
    comfyui_timeout_sec: float = 300.0
    comfyui_poll_interval_sec: float = 2.0

    # === Whitelist & limits ===
    whitelist_raw: str = ""
    """Comma-separated telegram user IDs (2-5 человек). Парсится в .whitelist.
    Env var: IMAGEN_WHITELIST_RAW."""

    per_user_concurrent: int = 1
    per_hour_limit: int = 30
    per_day_limit: int = 200
    global_per_hour_limit: int = 100

    # === Security ===
    deny_on_empty_whitelist: bool = False
    """If True, an empty IMAGEN_WHITELIST_RAW denies ALL access (deny-by-default).
    Recommended for production: set IMAGEN_DENY_ON_EMPTY_WHITELIST=true in .env.
    Default (False) keeps the historical dev convenience of open access.
    Env var: IMAGEN_DENY_ON_EMPTY_WHITELIST."""

    # === Storage ===
    db_path: Path = Path("~/imagen-data/db/imagen.db")
    output_dir: Path = Path("~/imagen-data/output")
    log_dir: Path = Path("~/imagen-data/logs")
    workflows_dir: Path = Path("~/imagen-data/workflows")
    cache_dir: Path = Path("~/imagen-data/cache")

    # === Defaults ===
    default_model: Literal["flux1", "flux2"] = "flux1"
    default_aspect: Literal["1:1", "3:4", "4:3", "9:16", "16:9"] = "1:1"
    default_steps_flux1: int = 20
    default_steps_flux2: int = 28

    # === Behavior ===
    nsfw_mode: Literal["allow", "block", "warn"] = "allow"
    log_prompts: Literal["full", "hash", "none"] = "full"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # === Throttling (anti-spam) ===
    throttle_rate_limit: float = 1.0
    """Sliding-window rate limit (messages per second) per user."""

    throttle_rate_burst: int = 3
    """Burst capacity before throttling kicks in."""

    # === Ollama (prompt polishing) ===
    ollama_base_url: str = "http://localhost:11434"
    """Ollama API endpoint (local or remote)."""

    ollama_model: str = "qwen2.5:7b-instruct-q6_K"
    """Default model for prompt polishing. Tested locally: 142 tok/s on RTX 5070 Ti."""

    ollama_timeout_sec: float = 30.0
    """Ollama request timeout."""

    ollama_max_tokens: int = 256
    """Max tokens in polished prompt output."""

    polish_short_threshold_chars: int = 50
    """Prompts shorter than this are auto-polished (verbatim is too thin)."""

    polish_short_threshold_words: int = 5
    """Prompts with fewer words than this are auto-polished."""

    polish_enabled: bool = True
    """Master switch for the polishing service. Disable to always use verbatim."""

    # === ComfyUI models (проверены на 192.168.78.100) ===
    model_flux1_checkpoint: str = "flux1-dev-fp8.safetensors"
    model_flux1_vae: str = ""  # пусто = встроен в чекпойнт
    model_flux2_unet: str = "flux1-dev.safetensors"
    model_flux2_clip_t5: str = "t5xxl_fp8_e4m3fn.safetensors"
    model_flux2_clip_l: str = "clip_l.safetensors"
    model_flux2_vae: str = "flux-vae-bf16.safetensors"

    model_config = SettingsConfigDict(
        env_prefix="IMAGEN_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # === Validators ===
    @field_validator(
        "db_path",
        "output_dir",
        "log_dir",
        "workflows_dir",
        "cache_dir",
        mode="before",
    )
    @classmethod
    def _expand_paths(cls, v: Path | str) -> Path:
        return _expand_path(v)

    @field_validator(
        "log_dir",
        "output_dir",
        "workflows_dir",
        "cache_dir",
        mode="after",
    )
    @classmethod
    def _ensure_dirs_exist(cls, v: Path) -> Path:
        """Создаём каталоги при загрузке конфига (если их нет)."""
        v.mkdir(parents=True, exist_ok=True)
        return v

    # === Computed properties ===
    @property
    def whitelist(self) -> list[int]:
        """Парсит comma-separated whitelist в список int."""
        if not self.whitelist_raw:
            return []
        return [int(x.strip()) for x in self.whitelist_raw.split(",") if x.strip().isdigit()]

    @property
    def database_url(self) -> str:
        """aiosqlite-compatible URL."""
        return f"sqlite:///{self.db_path}"


# === Singleton ===
_settings: Settings | None = None


def get_settings() -> Settings:
    """Получить или создать глобальный инстанс Settings."""
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings() -> None:
    """Reset the cached singleton (test helper)."""
    global _settings
    _settings = None


# Удобный alias — в коде используем `from imagen.config import settings`
# и затем `settings.comfyui_base_url`. При первом обращении загрузится.
class _LazySettings:
    """Proxy для ленивой инициализации settings."""

    def __getattr__(self, name: str):
        return getattr(get_settings(), name)

    def __setattr__(self, name: str, value) -> None:
        setattr(get_settings(), name, value)


settings = _LazySettings()
