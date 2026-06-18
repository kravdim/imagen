"""Structured logging с structlog и ротацией файлов.

См. SPEC.md п.13 для формата и политики логирования.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path
from typing import Any

import structlog


def setup_logging(
    log_dir: Path,
    level: str = "INFO",
    log_prompts: str = "full",
    json_to_stdout: bool = False,
) -> None:
    """Настройка логирования.

    Args:
        log_dir: каталог для файлов логов (создаётся при необходимости).
        level: уровень логирования (DEBUG/INFO/WARNING/ERROR/CRITICAL).
        log_prompts: full|hash|none — что делать с промптами в логах.
        json_to_stdout: True для JSON-вывода в stdout (для promtail/loki), False для human-readable.
    """
    log_dir.mkdir(parents=True, exist_ok=True)

    # === File handler с ротацией ===
    file_handler = logging.handlers.RotatingFileHandler(
        filename=log_dir / "imagen.log",
        maxBytes=50 * 1024 * 1024,  # 50 MB
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)  # в файл пишем всё
    file_handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )

    # === Stdout handler ===
    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setLevel(getattr(logging, level.upper(), logging.INFO))
    if json_to_stdout:
        # JSON для машинного парсинга
        stdout_handler.setFormatter(logging.Formatter("%(message)s"))
    else:
        # Human-readable для dev
        stdout_handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s [%(levelname)-8s] %(name)s: %(message)s",
                datefmt="%H:%M:%S",
            )
        )

    # === Root logger ===
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)
    # Удаляем дефолтные хендлеры (на случай повторного вызова)
    root_logger.handlers.clear()
    root_logger.addHandler(file_handler)
    root_logger.addHandler(stdout_handler)

    # === structlog config ===
    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    if json_to_stdout:
        # Для машинного парсинга
        renderer: Any = structlog.processors.JSONRenderer()
    else:
        # Для людей — цветной вывод в dev
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # Подключаем рендерер к stdlib форматтеру для совместимости
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )
    file_handler.setFormatter(formatter)
    # stdout остаётся с обычным форматтером (structlog сам рендерит)

    # === Глушилка шумных библиотек ===
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    logging.getLogger("aiogram.middlewares").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """Получить structlog-логгер.

    Использование:
        from imagen.logging import get_logger
        log = get_logger(__name__)
        log.info("event_name", key=value, ...)
    """
    return structlog.get_logger(name)
