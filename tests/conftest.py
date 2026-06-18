"""Pytest configuration and shared fixtures."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Добавляем корень проекта в sys.path для импорта imagen
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(autouse=True)
def _isolate_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Перенаправляем все storage-пути в tmp_path для тестов.

    autouse=True — фикстура применяется ко всем тестам автоматически.
    """
    monkeypatch.setenv("IMAGEN_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("IMAGEN_OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setenv("IMAGEN_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("IMAGEN_WORKFLOWS_DIR", str(tmp_path / "workflows"))
    monkeypatch.setenv("IMAGEN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("IMAGEN_TELEGRAM_BOT_TOKEN", "TEST_TOKEN")
    monkeypatch.setenv("IMAGEN_TELEGRAM_ADMIN_ID", "12345")
    # Test whitelist behavior independently of .env file; tests that need
    # specific values will override via their own monkeypatch.
    monkeypatch.setenv("IMAGEN_WHITELIST_RAW", "")
    monkeypatch.setenv("IMAGEN_DENY_ON_EMPTY_WHITELIST", "false")
    # Сбрасываем singleton cache чтобы новые env vars применились
    import imagen.config

    imagen.config._settings = None


@pytest.fixture
def mock_comfyui_url() -> str:
    """URL мокового ComfyUI для тестов."""
    return "http://test-comfyui:8188"
