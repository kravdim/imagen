"""Stage 1: smoke test — модуль импортируется, settings загружаются."""

from __future__ import annotations

from imagen import __version__
from imagen.config import Settings, get_settings


def test_version_is_string() -> None:
    assert isinstance(__version__, str)
    assert __version__ == "0.1.0"


def test_settings_singleton() -> None:
    s1 = get_settings()
    s2 = get_settings()
    assert s1 is s2


def test_settings_defaults(tmp_path) -> None:
    """Defaults: load Settings без .env файла (только класс-дефолты)."""
    # Создаём пустой .env в tmp чтобы pydantic не нашёл рабочий .env
    env_file = tmp_path / "empty.env"
    env_file.touch()
    s = Settings(_env_file=str(env_file))
    assert s.use_webhook is False
    assert s.default_model == "flux1"
    assert s.nsfw_mode == "allow"
    assert s.log_level == "INFO"
    assert s.default_aspect == "1:1"


def test_whitelist_parsing() -> None:
    s = Settings(whitelist_raw="111,222, 333,abc,444")
    assert s.whitelist == [111, 222, 333, 444]


def test_whitelist_empty() -> None:
    s = Settings(whitelist_raw="")
    assert s.whitelist == []


def test_paths_expand_user(tmp_path) -> None:
    env_file = tmp_path / "empty.env"
    env_file.touch()
    s = Settings(
        _env_file=str(env_file), output_dir="~/test_imagen_output", log_dir="~/test_imagen_logs"
    )
    assert str(s.output_dir).startswith(str(s.output_dir.expanduser().parent))
    assert "~" not in str(s.output_dir)


def test_comfyui_models_default(tmp_path) -> None:
    env_file = tmp_path / "empty.env"
    env_file.touch()
    s = Settings(_env_file=str(env_file))
    assert s.model_flux1_checkpoint == "flux1-dev-fp8.safetensors"
    assert s.model_flux2_unet == "flux1-dev.safetensors"
    assert s.model_flux2_clip_t5 == "t5xxl_fp8_e4m3fn.safetensors"
    assert s.model_flux2_vae == "flux-vae-bf16.safetensors"


def test_log_dir_created(tmp_path) -> None:
    env_file = tmp_path / "empty.env"
    env_file.touch()
    log_dir = tmp_path / "new_logs_dir"
    s = Settings(_env_file=str(env_file), log_dir=log_dir)
    assert s.log_dir.exists()
    assert s.log_dir.is_dir()
