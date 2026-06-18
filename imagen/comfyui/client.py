"""ComfyUI HTTP API клиент.

Используется:
- В Stage 2: базовая функциональность (submit, wait_for_result, download)
- В Stage 3+: интегрируется в GenerationService
- В Stage 7+: возможно WebSocket (не реализовано в v1)

Endpoints (из SPEC п.8.1):
- POST /prompt                — постановка задачи
- GET  /history/{prompt_id}   — получение результата
- GET  /queue                 — текущая очередь
- GET  /view                  — скачивание файла
- GET  /models/{folder}       — список моделей (для валидации)
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import structlog

from imagen.comfyui.exceptions import (
    ComfyUIBadRequest,
    ComfyUIConnectionError,
    ComfyUIError,
    ComfyUIHTTPError,
    ComfyUIRetryExhausted,
    ComfyUIServerError,
    ComfyUITimeoutError,
)
from imagen.comfyui.workflows.loader import (
    generate_client_id,
)

log = structlog.get_logger(__name__)


@dataclass
class GenerationResult:
    """Результат успешной генерации."""

    prompt_id: str
    filename: str
    subfolder: str
    type: str  # "output" | "temp" | "input"
    width: int
    height: int
    seed: int
    duration_sec: float = 0.0
    extra_files: list[dict] = field(default_factory=list)


@dataclass
class QueueStatus:
    """Текущее состояние очереди ComfyUI."""

    running: list[dict] = field(default_factory=list)
    pending: list[dict] = field(default_factory=list)


# === Retry-декоратор ===

_DEFAULT_RETRY_ATTEMPTS = 3
_DEFAULT_RETRY_BACKOFF = 1.0  # секунды; backoff = attempt * backoff
_DEFAULT_RETRYABLE_STATUSES = (502, 503, 504)  # не 4xx (битый workflow), а именно серверные


def _is_retryable_exception(exc: BaseException) -> bool:
    """Какие исключения ретраим."""
    return isinstance(exc, (ComfyUIConnectionError, httpx.TimeoutException, httpx.NetworkError))


def _is_retryable_status(status: int) -> bool:
    return status in _DEFAULT_RETRYABLE_STATUSES


class ComfyUIClient:
    """Async клиент к ComfyUI HTTP API.

    Использование:
        async with ComfyUIClient("http://78.100:8188") as client:
            prompt_id = await client.submit(workflow)
            result = await client.wait_for_result(prompt_id)
            image_bytes = await client.download_output(result.filename)
    """

    def __init__(
        self,
        base_url: str,
        *,
        timeout_sec: float = 300.0,
        poll_interval_sec: float = 2.0,
        retry_attempts: int = _DEFAULT_RETRY_ATTEMPTS,
        retry_backoff_sec: float = _DEFAULT_RETRY_BACKOFF,
        client_id: str | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = httpx.Timeout(timeout_sec, connect=10.0)
        self._poll_interval = poll_interval_sec
        self._retry_attempts = retry_attempts
        self._retry_backoff = retry_backoff_sec
        self._client_id = client_id or generate_client_id()
        self._http: httpx.AsyncClient | None = None

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def client_id(self) -> str:
        return self._client_id

    async def __aenter__(self) -> ComfyUIClient:
        self._http = httpx.AsyncClient(
            timeout=self._timeout,
            headers={"User-Agent": "imagen-bot/0.1"},
        )
        log.info("comfyui_client_opened", base_url=self._base_url, client_id=self._client_id)
        return self

    async def __aexit__(self, *args: Any) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None
            log.info("comfyui_client_closed")

    def _ensure_http(self) -> httpx.AsyncClient:
        if self._http is None:
            raise RuntimeError("ComfyUIClient not initialized — use 'async with'")
        return self._http

    # === HTTP wrapper with retry ===

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict | None = None,
        params: dict | None = None,
    ) -> httpx.Response:
        """HTTP-запрос с retry на сетевые ошибки и 5xx."""
        url = f"{self._base_url}{path}"
        client = self._ensure_http()
        last_exc: BaseException | None = None

        for attempt in range(1, self._retry_attempts + 1):
            try:
                response = await client.request(method, url, json=json, params=params)
            except (httpx.TimeoutException, httpx.NetworkError) as e:
                last_exc = e
                log.warning(
                    "comfyui_request_network_error",
                    method=method,
                    url=url,
                    attempt=attempt,
                    max_attempts=self._retry_attempts,
                    error=str(e),
                )
                if attempt == self._retry_attempts:
                    raise ComfyUIConnectionError(
                        f"Network error after {attempt} attempts: {e}",
                        url=url,
                    ) from e
                await asyncio.sleep(attempt * self._retry_backoff)
                continue
            except Exception as e:
                # Непредвиденная ошибка — не ретраим
                raise ComfyUIError(
                    f"Unexpected error: {e}",
                    url=url,
                    details=type(e).__name__,
                ) from e

            # Успешный HTTP-ответ (включая 4xx/5xx)
            if response.status_code < 400:
                return response

            # 4xx/5xx — ретраим только 502/503/504
            if _is_retryable_status(response.status_code):
                last_exc = None
                log.warning(
                    "comfyui_request_retryable_status",
                    method=method,
                    url=url,
                    status=response.status_code,
                    attempt=attempt,
                    max_attempts=self._retry_attempts,
                )
                if attempt == self._retry_attempts:
                    raise ComfyUIServerError(
                        f"Server error {response.status_code} after {attempt} attempts",
                        status_code=response.status_code,
                        url=url,
                        body=response.text[:500],
                    )
                await asyncio.sleep(attempt * self._retry_backoff)
                continue

            # Неретраибельный 4xx
            if response.status_code == 400:
                raise ComfyUIBadRequest(
                    "Bad request (likely invalid workflow)",
                    status_code=400,
                    url=url,
                    body=response.text[:500],
                )
            raise ComfyUIHTTPError(
                f"HTTP error {response.status_code}",
                status_code=response.status_code,
                url=url,
                body=response.text[:500],
            )

        # Сюда не должны попасть
        raise ComfyUIRetryExhausted(
            f"All {self._retry_attempts} attempts exhausted",
            url=url,
            details=str(last_exc) if last_exc else None,
        )

    # === Endpoints ===

    async def health_check(self) -> bool:
        """Проверка доступности ComfyUI + список чекпойнтов."""
        try:
            r = await self._request("GET", "/models/checkpoints")
            data = r.json()
            return isinstance(data, list) and len(data) > 0
        except ComfyUIError as e:
            log.warning("comfyui_health_failed", error=str(e))
            return False

    async def list_checkpoints(self) -> list[str]:
        r = await self._request("GET", "/models/checkpoints")
        return r.json()

    async def list_loras(self) -> list[str]:
        r = await self._request("GET", "/models/loras")
        return r.json()

    async def list_vae(self) -> list[str]:
        r = await self._request("GET", "/models/vae")
        return r.json()

    async def get_queue(self) -> QueueStatus:
        r = await self._request("GET", "/queue")
        data = r.json()
        return QueueStatus(
            running=data.get("queue_running", []),
            pending=data.get("queue_pending", []),
        )

    async def submit(self, workflow: dict) -> str:
        """Постановка задачи в очередь ComfyUI. Возвращает prompt_id."""
        payload = {
            "prompt": workflow,
            "client_id": self._client_id,
        }
        r = await self._request("POST", "/prompt", json=payload)
        data = r.json()
        prompt_id = data.get("prompt_id")
        if not prompt_id:
            raise ComfyUIError(
                "ComfyUI returned no prompt_id",
                url=f"{self._base_url}/prompt",
                details=str(data)[:500],
            )
        log.info("comfyui_prompt_submitted", prompt_id=prompt_id, nodes=len(workflow))
        return prompt_id

    async def get_history(self, prompt_id: str) -> dict | None:
        """Получить историю по prompt_id. Возвращает None если ещё не готово."""
        r = await self._request("GET", f"/history/{prompt_id}")
        data = r.json()
        return data.get(prompt_id)

    async def interrupt(self, prompt_id: str) -> None:
        """Прервать генерацию (если поддерживается ComfyUI)."""
        try:
            await self._request("POST", "/interrupt", json={"prompt_id": prompt_id})
            log.info("comfyui_prompt_interrupted", prompt_id=prompt_id)
        except ComfyUIError as e:
            log.warning("comfyui_interrupt_failed", prompt_id=prompt_id, error=str(e))

    async def wait_for_result(
        self,
        prompt_id: str,
        *,
        timeout_sec: float | None = None,
        poll_interval_sec: float | None = None,
    ) -> GenerationResult:
        """Поллинг /history/{prompt_id} до завершения.

        Args:
            prompt_id: ID от submit().
            timeout_sec: таймаут (default = self._timeout).
            poll_interval_sec: интервал поллинга (default = self._poll_interval).

        Raises:
            ComfyUITimeoutError: если результат не появился за timeout_sec.
        """
        timeout = timeout_sec or self._timeout.connect * 30  # use timeout.connect as proxy
        # Use the timeout_sec from constructor instead, but fall back if not set
        if timeout_sec is None:
            timeout = 300.0  # default match comfyui_timeout_sec
        interval = poll_interval_sec or self._poll_interval
        deadline = time.monotonic() + timeout
        start = time.monotonic()

        log.info(
            "comfyui_waiting_for_result",
            prompt_id=prompt_id,
            timeout_sec=timeout,
            poll_interval_sec=interval,
        )

        attempt = 0
        while time.monotonic() < deadline:
            attempt += 1
            try:
                history = await self.get_history(prompt_id)
            except ComfyUIBadRequest:
                # /history/{prompt_id} может вернуть 400 если prompt_id не найден
                # (ComfyUI вычистил историю или ещё не дошёл до записи)
                log.debug("comfyui_history_not_ready", prompt_id=prompt_id, attempt=attempt)
                await asyncio.sleep(interval)
                continue

            if history is not None:
                # История есть — проверяем статус
                status = history.get("status", {})

                # Сначала проверяем execution_error (ComfyUI мог завершить задачу с ошибкой)
                # ComfyUI может вернуть messages в двух форматах:
                #   новый: [[type_str, data_dict], ...]
                #   старый: [{"type": ..., "data": ...}, ...]
                messages = status.get("messages", [])
                for msg in messages:
                    if isinstance(msg, list) and len(msg) >= 2:
                        msg_type, msg_data = msg[0], msg[1]
                    elif isinstance(msg, dict):
                        msg_type = msg.get("type")
                        msg_data = msg.get("data", {})
                    else:
                        continue
                    if msg_type == "execution_error":
                        error_msg = (
                            msg_data.get("message", "Unknown error")
                            if isinstance(msg_data, dict)
                            else str(msg_data)
                        )
                        raise ComfyUIError(
                            f"ComfyUI execution error: {error_msg}",
                            url=f"{self._base_url}/history/{prompt_id}",
                            details=str(msg)[:500],
                        )

                if status.get("completed", False):
                    # Готово! Извлекаем результат
                    outputs = history.get("outputs", {})
                    duration = time.monotonic() - start
                    result = self._parse_outputs(prompt_id, outputs, history, duration)
                    if result is None:
                        raise ComfyUIError(
                            "Generation completed but no images in output",
                            url=f"{self._base_url}/history/{prompt_id}",
                            details=str(outputs)[:500],
                        )
                    log.info(
                        "comfyui_generation_done",
                        prompt_id=prompt_id,
                        filename=result.filename,
                        duration_sec=round(duration, 2),
                        seed=result.seed,
                    )
                    return result

            await asyncio.sleep(interval)

        # Таймаут
        waited = time.monotonic() - start
        log.error("comfyui_timeout", prompt_id=prompt_id, waited_sec=round(waited, 1))
        raise ComfyUITimeoutError(
            f"Generation did not complete in {waited:.1f}s",
            prompt_id=prompt_id,
            waited_sec=waited,
        )

    def _parse_outputs(
        self, prompt_id: str, outputs: dict, history: dict, duration: float
    ) -> GenerationResult | None:
        """Извлечь первое изображение из outputs ComfyUI.

        Структура history:
            {
              "prompt": [<num>, "<str>", <api_dict>, ...],
              "outputs": {"<node_id>": {"images": [{"filename", "subfolder", "type"}]}},
              "status": {...}
            }
        """
        # outputs = {"9": {"images": [{"filename": "...", "subfolder": "...", "type": "output"}]}}
        for _node_id, node_output in outputs.items():
            images = node_output.get("images", [])
            if not images:
                continue
            first = images[0]

            # Ищем seed/width/height в api_dict (prompt[2])
            seed, w, h = 0, 0, 0
            prompt_data = history.get("prompt", [])
            if len(prompt_data) >= 3 and isinstance(prompt_data[2], dict):
                api_dict = prompt_data[2]
                for node in api_dict.values():
                    if not isinstance(node, dict):
                        continue
                    inputs = node.get("inputs", {})
                    if node.get("class_type") == "KSampler" and seed == 0:
                        try:
                            seed = int(inputs.get("seed", 0))
                        except (TypeError, ValueError):
                            pass
                    if node.get("class_type") == "EmptyLatentImage" and w == 0:
                        try:
                            w = int(inputs.get("width", 0))
                            h = int(inputs.get("height", 0))
                        except (TypeError, ValueError):
                            pass

            return GenerationResult(
                prompt_id=prompt_id,
                filename=first.get("filename", ""),
                subfolder=first.get("subfolder", ""),
                type=first.get("type", "output"),
                width=w,
                height=h,
                seed=seed,
                duration_sec=duration,
                extra_files=images[1:],
            )
        return None

    async def download_output(
        self,
        filename: str,
        *,
        subfolder: str = "",
        type_: str = "output",
    ) -> bytes:
        """Скачать сгенерированный файл через /view."""
        params = {"filename": filename, "type": type_}
        if subfolder:
            params["subfolder"] = subfolder
        r = await self._request("GET", "/view", params=params)
        return r.content

    async def save_output(
        self,
        filename: str,
        dest: Path,
        *,
        subfolder: str = "",
        type_: str = "output",
    ) -> Path:
        """Скачать и сохранить в локальный файл. Возвращает путь."""
        content = await self.download_output(filename, subfolder=subfolder, type_=type_)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        log.info("comfyui_output_saved", filename=filename, dest=str(dest), bytes=len(content))
        return dest
