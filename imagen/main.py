"""Главный модуль: startup, health-check, graceful shutdown, bot polling.

Этап 6: создаёт ComfyUI client + orchestrator + запускает aiogram polling.
"""

from __future__ import annotations

import asyncio
import signal
import sys
from pathlib import Path

import httpx

from imagen import __version__
from imagen.bot import create_bot, create_dispatcher
from imagen.bot.handlers import router as commands_router
from imagen.comfyui.client import ComfyUIClient
from imagen.comfyui.workflows.loader import WorkflowLoader
from imagen.config import settings
from imagen.logging import get_logger, setup_logging
from imagen.services.ollama import OllamaClient
from imagen.services.orchestrator import GenerationOrchestrator, set_orchestrator
from imagen.services.polisher import PromptPolisher
from imagen.services.storage import ImageStorage

log = get_logger(__name__)


async def check_comfyui_health(timeout_sec: float = 5.0) -> bool:
    """Проверка доступности ComfyUI.

    Returns:
        True если ComfyUI отвечает, False при любой ошибке.
    """
    url = f"{settings.comfyui_base_url}/models/checkpoints"
    try:
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            r = await client.get(url)
            r.raise_for_status()
            data = r.json()
            log.info(
                "comfyui_health_ok",
                url=settings.comfyui_base_url,
                checkpoints=len(data) if isinstance(data, list) else None,
            )
            return True
    except httpx.ConnectError as e:
        log.error("comfyui_health_connect_error", url=settings.comfyui_base_url, error=str(e))
        return False
    except httpx.TimeoutException:
        log.error("comfyui_health_timeout", url=settings.comfyui_base_url, timeout=timeout_sec)
        return False
    except httpx.HTTPStatusError as e:
        log.error(
            "comfyui_health_http_error",
            url=settings.comfyui_base_url,
            status=e.response.status_code,
        )
        return False
    except Exception as e:
        log.error("comfyui_health_unknown_error", error=str(e), error_type=type(e).__name__)
        return False


async def run() -> None:
    """Главная async-точка входа."""
    # 1. Настройка логирования
    setup_logging(
        log_dir=Path(settings.log_dir),
        level=settings.log_level,
        log_prompts=settings.log_prompts,
    )

    log.info(
        "imagen_starting",
        version=__version__,
        comfyui_url=settings.comfyui_base_url,
        output_dir=str(settings.output_dir),
        db_path=str(settings.db_path),
        whitelist_size=len(settings.whitelist),
    )

    # 2. Health-check ComfyUI
    comfyui_ok = await check_comfyui_health(timeout_sec=5.0)
    if not comfyui_ok:
        log.warning(
            "comfyui_unreachable_at_startup",
            message="ComfyUI недоступен. Бот запустится всё равно и будет повторять health-check на каждый запрос.",
        )

    # 3. Create bot + dispatcher
    if not settings.telegram_bot_token:
        log.error(
            "telegram_token_not_set",
            message="IMAGEN_TELEGRAM_BOT_TOKEN пустой. Укажи токен в .env.",
        )
        return

    bot = create_bot()
    dp = create_dispatcher()
    dp.include_router(commands_router)

    bot_info = await bot.get_me()
    log.info(
        "telegram_bot_connected",
        bot_id=bot_info.id,
        username=bot_info.username,
        full_name=bot_info.full_name,
    )

    # 4. Build orchestrator
    comfyui_client = ComfyUIClient(
        base_url=settings.comfyui_base_url,
        timeout_sec=settings.comfyui_timeout_sec,
        poll_interval_sec=settings.comfyui_poll_interval_sec,
    )
    workflow_loader = WorkflowLoader(workflows_dir=Path(settings.workflows_dir))
    polisher = PromptPolisher(ollama_client_factory=OllamaClient)
    storage = ImageStorage(output_dir=Path(settings.output_dir))

    # Open ComfyUI HTTP session
    await comfyui_client.__aenter__()
    try:
        orchestrator = GenerationOrchestrator(
            comfyui_client=comfyui_client,
            workflow_loader=workflow_loader,
            polisher=polisher,
            storage=storage,
        )
        set_orchestrator(orchestrator)
        log.info("orchestrator_ready")

        # 5. Setup signal handlers for graceful shutdown
        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()

        def _signal_handler() -> None:
            log.info("imagen_signal_received")
            stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, _signal_handler)

        # 6. Start polling in background; wait for stop signal
        log.info("imagen_polling_started", message="Ожидаю сообщения в Telegram")
        polling_task = asyncio.create_task(
            dp.start_polling(bot, handle_signals=False)
        )

        # Wait for stop signal
        await stop_event.wait()

        # 7. Graceful shutdown
        log.info("imagen_stopping")
        polling_task.cancel()
        try:
            await polling_task
        except asyncio.CancelledError:
            pass
    finally:
        # Always close the ComfyUI HTTP session
        await comfyui_client.__aexit__(None, None, None)
        log.info("comfyui_client_closed")

    await bot.session.close()
    log.info("imagen_stopped")


def main() -> int:
    """Синхронная точка входа — обёртка для asyncio.run() с обработкой ошибок."""
    try:
        asyncio.run(run())
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as e:
        print(f"FATAL: {type(e).__name__}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
