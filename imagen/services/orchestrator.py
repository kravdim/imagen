"""Generation orchestrator: ties together polisher + ComfyUI + DB + storage.

Flow:
1. Check rate limits (per-hour, per-day)
2. Polish prompt (decide verbatim vs polished mode)
3. Create generation row in DB (status='pending')
4. Build workflow JSON with user settings
5. Submit to ComfyUI (status='submitting')
6. Poll for completion (status='in_progress'), calling progress_callback
7. Download image from ComfyUI
8. Save to disk via ImageStorage
9. Update DB (status='completed', filename, size, time_ms, seed)
10. Return GenerationOutcome — caller sends photo to Telegram

The orchestrator is decoupled from the bot. It takes callbacks for progress
updates and a DB factory for connections. This makes it testable without aiogram.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timezone, datetime, timedelta
from pathlib import Path
from typing import Any

from imagen.comfyui.client import ComfyUIClient
from imagen.comfyui.exceptions import ComfyUIError
from imagen.comfyui.prompts import get_resolution
from imagen.comfyui.workflows.loader import (
    GenerationParams,
    WorkflowLoader,
    generate_seed,
)
from imagen.config import settings
from imagen.db.database import open_connection
from imagen.db.migrations import DEFAULT_MIGRATIONS_DIR, run_migrations
from imagen.db.repository import GenerationsRepository, UsersRepository
from imagen.logging import get_logger
from imagen.services.polisher import PolishedPrompt, PromptPolisher
from imagen.services.storage import ImageStorage

logger = get_logger(__name__)


# === Public types ===

@dataclass(frozen=True)
class UserGenSettings:
    """User's current session settings (subset of UserSettings we need)."""

    user_id: int
    model: str  # 'flux1' | 'flux2'
    aspect: str  # '1:1' | '3:4' | etc.
    steps: int  # 0 = use model default
    seed: int | None  # None = random
    negative: str | None
    force_mode: str | None = None  # 'verbatim' | 'polished' | None (auto)


ProgressCallback = Callable[[str, dict[str, Any]], Awaitable[None]]
"""Async callback for progress updates.

Called with (stage, info_dict) where stages are:
- 'polishing' — running LLM enhancement
- 'submitting' — sending workflow to ComfyUI
- 'running' — ComfyUI is generating
- 'downloading' — fetching image from ComfyUI
- 'saving' — writing to local storage
"""


class GenerationOutcome:
    """Result of a generation request.

    Use `success` to check the outcome; then access the appropriate field:
    - On success: `generation` (DB row), `image_path` (absolute), `polished`
    - On failure: `error` (string), `generation` (DB row, may be None)
    """

    def __init__(
        self,
        *,
        success: bool,
        generation_id: int | None = None,
        image_path: Path | None = None,
        image_bytes: int | None = None,
        duration_sec: float | None = None,
        polished: PolishedPrompt | None = None,
        error: str | None = None,
        seed: int | None = None,
    ) -> None:
        self.success = success
        self.generation_id = generation_id
        self.image_path = image_path
        self.image_bytes = image_bytes
        self.duration_sec = duration_sec
        self.polished = polished
        self.error = error
        self.seed = seed

    def __repr__(self) -> str:
        if self.success:
            duration = (
                f"{self.duration_sec:.1f}s" if self.duration_sec is not None else "n/a"
            )
            return (
                f"GenerationOutcome(success=True, generation_id={self.generation_id}, "
                f"image_path={self.image_path}, duration={duration})"
            )
        return f"GenerationOutcome(success=False, error={self.error!r})"


# === Orchestrator ===

def _open_db():
    """Open DB connection with migrations applied."""
    conn = open_connection(settings.db_path)
    run_migrations(conn, DEFAULT_MIGRATIONS_DIR)
    return conn


class RateLimitExceeded(Exception):
    """Raised when user has hit a rate limit."""

    def __init__(self, message: str, retry_after_sec: int) -> None:
        super().__init__(message)
        self.retry_after_sec = retry_after_sec


class OrchestratorError(Exception):
    """Base orchestrator error."""


class GenerationOrchestrator:
    """Coordinates the full generation pipeline.

    The orchestrator is long-lived (one per bot process). It holds:
    - A ComfyUI client (long-lived HTTP session)
    - A workflow loader (cached templates)
    - A prompt polisher
    - An image storage
    - Per-user semaphores (for concurrent-request limiting)

    DB connections are opened per-call (SQLite + WAL is fine for this).
    """

    def __init__(
        self,
        comfyui_client: ComfyUIClient,
        workflow_loader: WorkflowLoader,
        polisher: PromptPolisher,
        storage: ImageStorage,
    ) -> None:
        self._comfyui = comfyui_client
        self._workflows = workflow_loader
        self._polisher = polisher
        self._storage = storage

        # Per-user concurrency limit
        self._user_semaphores: dict[int, asyncio.Semaphore] = {}
        logger.info(
            "orchestrator_initialized",
            per_user_concurrent=settings.per_user_concurrent,
        )

    def _get_user_semaphore(self, user_id: int) -> asyncio.Semaphore:
        """Lazy-create a per-user semaphore for concurrency limiting."""
        if user_id not in self._user_semaphores:
            self._user_semaphores[user_id] = asyncio.Semaphore(
                settings.per_user_concurrent
            )
        return self._user_semaphores[user_id]

    # === Rate limit checks ===

    def _check_rate_limits(self, user_id: int) -> None:
        """Raise RateLimitExceeded if user is over their limits.

        Checks per-user first (cheap), then global quota (sum of all users).
        Both are necessary: per-user protects from one noisy user, global
        protects the shared ComfyUI/GPU from runaway usage in aggregate.
        """
        conn = _open_db()
        try:
            repo = GenerationsRepository(conn)
            now = datetime.now(timezone.utc)

            # Per-hour limit
            hour_ago = (now - timedelta(hours=1)).isoformat()
            hour_count = repo.count_in_window(user_id, hour_ago)
            if hour_count >= settings.per_hour_limit:
                # Retry after: when the oldest of the hour's gens leaves the window
                # Conservative: just say "wait 1 hour"
                raise RateLimitExceeded(
                    f"Per-hour limit reached: {hour_count}/{settings.per_hour_limit}",
                    retry_after_sec=3600,
                )

            # Per-day limit
            day_ago = (now - timedelta(hours=24)).isoformat()
            day_count = repo.count_in_window(user_id, day_ago)
            if day_count >= settings.per_day_limit:
                raise RateLimitExceeded(
                    f"Per-day limit reached: {day_count}/{settings.per_day_limit}",
                    retry_after_sec=86400,
                )

            # Global per-hour limit (sum across all users). 0 = disabled.
            # Checked AFTER per-user so a fresh user on a saturated system
            # still gets a meaningful "Global" message rather than per-user.
            global_limit = settings.global_per_hour_limit
            if global_limit > 0:
                global_hour_count = repo.count_all_in_window(hour_ago)
                if global_hour_count >= global_limit:
                    raise RateLimitExceeded(
                        f"Global per-hour limit reached: "
                        f"{global_hour_count}/{global_limit}",
                        retry_after_sec=3600,
                    )
        finally:
            conn.close()

    # === Main entrypoint ===

    async def generate(
        self,
        *,
        user_id: int,
        raw_prompt: str,
        user_settings: UserGenSettings,
        progress_callback: ProgressCallback | None = None,
    ) -> GenerationOutcome:
        """Run the full generation pipeline.

        Args:
            user_id: Telegram user ID.
            raw_prompt: User's original prompt (may be polished).
            user_settings: User's current model/aspect/steps/seed/negative.
            progress_callback: Optional async callback for progress updates.

        Returns:
            GenerationOutcome with success=True and image path, or
            success=False with an error message.
        """
        async with self._get_user_semaphore(user_id):
            try:
                return await self._do_generate(
                    user_id=user_id,
                    raw_prompt=raw_prompt,
                    user_settings=user_settings,
                    progress_callback=progress_callback,
                )
            except Exception as e:
                logger.exception("orchestrator_unexpected_error")
                return GenerationOutcome(success=False, error=f"Internal error: {e!s}")

    async def _do_generate(
        self,
        *,
        user_id: int,
        raw_prompt: str,
        user_settings: UserGenSettings,
        progress_callback: ProgressCallback | None = None,
    ) -> GenerationOutcome:
        # 1. Rate limit check
        try:
            self._check_rate_limits(user_id)
        except RateLimitExceeded as e:
            return GenerationOutcome(success=False, error=str(e))

        # 2. Polish prompt
        await _maybe_callback(progress_callback, "polishing", {"prompt": raw_prompt})
        polished = await self._polisher.polish(
            raw_prompt, force_mode=user_settings.force_mode
        )
        logger.info(
            "orchestrator_polish_done",
            user_id=user_id,
            mode=polished.mode,
            was_polished=polished.was_polished,
        )

        # 3. Create generation row (status='pending')
        gen_row = self._create_generation_row(
            user_id=user_id,
            polished=polished,
            user_settings=user_settings,
        )

        # From this point, if anything fails, mark the row as failed
        try:
            # 4. Build workflow
            await _maybe_callback(
                progress_callback, "submitting", {"generation_id": gen_row.id}
            )
            workflow = self._build_workflow(
                prompt=polished.final,
                model=user_settings.model,  # type: ignore[arg-type]
                aspect=user_settings.aspect,
                steps=user_settings.steps,
                seed=user_settings.seed,
                negative=user_settings.negative,
                generation_id=gen_row.id,
            )

            # 5. Submit to ComfyUI
            self._update_gen_status(gen_row.id, "submitting")
            comfyui_prompt_id = await self._comfyui.submit(workflow)
            self._update_comfyui_prompt_id(gen_row.id, comfyui_prompt_id)

            # 6. Poll for completion
            await _maybe_callback(
                progress_callback,
                "running",
                {"generation_id": gen_row.id, "comfyui_prompt_id": comfyui_prompt_id},
            )
            t0 = time.monotonic()
            gen_result = await self._comfyui.wait_for_result(
                comfyui_prompt_id,
                timeout_sec=settings.comfyui_timeout_sec,
                poll_interval_sec=settings.comfyui_poll_interval_sec,
            )
            duration_sec = time.monotonic() - t0

            # 7. Update to in_progress -> will go to completed after download
            self._update_gen_status(
                gen_row.id,
                "in_progress",
                error_message=None,
            )

            # 8. Download image
            await _maybe_callback(
                progress_callback,
                "downloading",
                {"generation_id": gen_row.id, "filename": gen_result.filename},
            )
            image_bytes = await self._comfyui.download_output(
                gen_result.filename,
                subfolder=gen_result.subfolder,
                type_=gen_result.type,
            )

            # 9. Save to disk
            await _maybe_callback(
                progress_callback, "saving", {"generation_id": gen_row.id}
            )
            relative_path = ImageStorage.make_relative_path(user_id, polished.final)
            abs_path, size = self._storage.save_bytes(image_bytes, relative_path)

            # 10. Mark completed
            self._update_gen_completed(
                gen_row.id,
                image_filename=relative_path,
                image_size_bytes=size,
                generation_time_ms=int(duration_sec * 1000),
                seed=gen_result.seed,
            )

            logger.info(
                "orchestrator_generation_complete",
                user_id=user_id,
                generation_id=gen_row.id,
                duration_sec=round(duration_sec, 2),
                size_bytes=size,
            )

            return GenerationOutcome(
                success=True,
                generation_id=gen_row.id,
                image_path=abs_path,
                image_bytes=size,
                duration_sec=duration_sec,
                polished=polished,
                seed=gen_result.seed,
            )

        except ComfyUIError as e:
            self._update_gen_status(
                gen_row.id, "failed", error_message=str(e)
            )
            logger.error(
                "orchestrator_comfyui_error",
                user_id=user_id,
                generation_id=gen_row.id,
                error=str(e),
            )
            return GenerationOutcome(
                success=False, generation_id=gen_row.id, error=str(e)
            )
        except Exception as e:
            self._update_gen_status(
                gen_row.id, "failed", error_message=f"Internal: {e!s}"
            )
            logger.exception("orchestrator_unexpected_during_gen")
            return GenerationOutcome(
                success=False, generation_id=gen_row.id, error=f"Internal error: {e!s}"
            )

    # === Workflow building ===

    def _build_workflow(
        self,
        *,
        prompt: str,
        model: str,
        aspect: str,
        steps: int,
        seed: int | None,
        generation_id: int,
        negative: str | None = None,
    ) -> dict[str, Any]:
        """Build the ComfyUI workflow dict from params + user settings."""
        resolution = get_resolution(aspect)
        final_seed = seed if seed is not None else generate_seed()
        filename_prefix = f"gen{generation_id}_{final_seed}"
        # Empty string when user did not set /negative (Flux ignores it anyway)
        negative_text = negative or ""

        # Get model-specific config from settings
        if model == "flux1":
            params = GenerationParams(
                prompt=prompt,
                model="flux1",  # type: ignore[arg-type]
                width=resolution.width,
                height=resolution.height,
                steps=steps if steps > 0 else settings.default_steps_flux1,
                cfg=1.0,
                sampler="euler",
                scheduler="simple",
                seed=final_seed,
                filename_prefix=filename_prefix,
                checkpoint_name=settings.model_flux1_checkpoint,
                negative=negative_text,
            )
        elif model == "flux2":
            params = GenerationParams(
                prompt=prompt,
                model="flux2",  # type: ignore[arg-type]
                width=resolution.width,
                height=resolution.height,
                steps=steps if steps > 0 else settings.default_steps_flux2,
                cfg=1.0,
                sampler="dpmpp_2m",
                scheduler="karras",
                seed=final_seed,
                filename_prefix=filename_prefix,
                unet_name=settings.model_flux2_unet,
                clip_t5_name=settings.model_flux2_clip_t5,
                clip_l_name=settings.model_flux2_clip_l,
                vae_name=settings.model_flux2_vae,
                negative=negative_text,
            )
        else:
            raise OrchestratorError(f"Unknown model: {model!r}")

        return self._workflows.render(params)

    # === DB helpers ===

    def _create_generation_row(
        self,
        *,
        user_id: int,
        polished: PolishedPrompt,
        user_settings: UserGenSettings,
    ):
        """Insert a new generation row with status='pending'."""
        conn = _open_db()
        try:
            # Make sure user exists
            UsersRepository(conn).upsert(
                user_id=user_id,
                username=None,
                first_name=None,
            )
            # Negative prompt: combine user-provided with default if any
            negative = user_settings.negative
            repo = GenerationsRepository(conn)
            return repo.create(
                user_id=user_id,
                mode=polished.mode,
                raw_prompt=polished.raw,
                final_prompt=polished.final,
                model=user_settings.model,
                width=0,  # will be updated from workflow (TODO: fetch from params)
                height=0,
                steps=user_settings.steps,
                cfg_scale=1.0,
                negative_prompt=negative,
                seed=user_settings.seed,  # may be None for random
            )
        finally:
            conn.close()

    def _update_gen_status(self, gen_id: int, status: str, **kwargs) -> None:
        conn = _open_db()
        try:
            GenerationsRepository(conn).update_status(gen_id, status, **kwargs)
        finally:
            conn.close()

    def _update_comfyui_prompt_id(self, gen_id: int, comfyui_prompt_id: str) -> None:
        conn = _open_db()
        try:
            repo = GenerationsRepository(conn)
            repo.update_status(
                gen_id, "submitting", comfyui_prompt_id=comfyui_prompt_id
            )
        finally:
            conn.close()

    def _update_gen_completed(
        self,
        gen_id: int,
        *,
        image_filename: str,
        image_size_bytes: int,
        generation_time_ms: int,
        seed: int,
    ) -> None:
        conn = _open_db()
        try:
            repo = GenerationsRepository(conn)
            repo.update_status(
                gen_id,
                "completed",
                image_filename=image_filename,
                image_size_bytes=image_size_bytes,
                generation_time_ms=generation_time_ms,
            )
            # Also update seed (it may have been null/random)
            if seed:
                repo.update_seed(gen_id, seed)
        finally:
            conn.close()


# === Helpers ===

async def _maybe_callback(
    cb: ProgressCallback | None,
    stage: str,
    info: dict[str, Any],
) -> None:
    """Call progress callback if provided, swallowing errors."""
    if cb is None:
        return
    try:
        await cb(stage, info)
    except Exception:
        logger.error("progress_callback_failed", stage=stage, exc_info=True)


# === Global singleton ===

_orchestrator: GenerationOrchestrator | None = None


def set_orchestrator(orch: GenerationOrchestrator) -> None:
    """Set the global orchestrator instance (called from main.py at startup)."""
    global _orchestrator
    _orchestrator = orch
    logger.info("orchestrator_set_in_module")


def get_orchestrator() -> GenerationOrchestrator | None:
    """Get the global orchestrator instance, or None if not initialized."""
    return _orchestrator
