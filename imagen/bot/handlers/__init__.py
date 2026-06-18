"""Bot command handlers: /start, /help, /cancel, /stats, /nsfw, /mode, /aspect, /steps, /seed, /negative.

In aiogram 3 we use Router and decorator-based handlers.
Each command handler is registered in main.py on the router.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from imagen.bot import texts
from imagen.bot.access import is_whitelisted
from imagen.bot.keyboards import (
    help_menu_keyboard,
    nsfw_keyboard,
    regen_keyboard,
)
from imagen.bot.user_settings import get_user_settings_store
from imagen.config import settings
from imagen.db.database import open_connection
from imagen.db.migrations import DEFAULT_MIGRATIONS_DIR, run_migrations
from imagen.db.repository import GenerationsRepository, UsersRepository
from imagen.services.orchestrator import (
    UserGenSettings,
    get_orchestrator,
)
from imagen.utils.errors import categorize_error

logger = logging.getLogger(__name__)

router = Router(name="commands")


def _open_db():
    """Open DB connection with migrations applied.

    Returns a connection in autocommit mode. Caller must close it.
    """
    conn = open_connection(settings.db_path)
    run_migrations(conn, DEFAULT_MIGRATIONS_DIR)
    return conn

# Allow these commands only for whitelisted users (except /start and /help)
ALLOWED_FOR_ALL = {"start", "help"}


# === States for FSM (e.g. /seed 12345, /negative ugly) ===
class UserInputStates(StatesGroup):
    waiting_seed = State()
    waiting_negative = State()
    waiting_steps = State()


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    """Greet user, show full help. Always allowed."""
    await message.answer(texts.welcome_text())


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    """Show short help with inline menu. Always allowed."""
    await message.answer(
        texts.help_short_text(),
        reply_markup=help_menu_keyboard(),
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    """Cancel current FSM state. Always allowed (no-op if no state)."""
    current_state = await state.get_state()
    if current_state is None:
        await message.answer("ℹ️ Нечего отменять.")
        return
    await state.clear()
    await message.answer("🚫 Отменено.")


# === Whitelist gate for all other commands/messages ===
@router.message(~F.text.startswith("/"))
async def whitelist_gate_text(message: Message) -> None:
    """Text messages: check whitelist, register user, proceed to generation.

    This is the main entry point for image generation. The actual generation
    is delegated to the orchestrator (set up in etapa 6). For now, we just
    acknowledge the prompt and log it.
    """
    if not is_whitelisted(message.from_user.id):
        await message.answer(texts.ERROR_NOT_WHITELISTED)
        return

    # Persist user (auto-upsert on first contact)
    _persist_user(message)

    prompt = (message.text or "").strip()
    if not prompt:
        await message.answer("⚠️ Пустой промпт.")
        return

    # Length sanity check (ComfyUI workflow has practical limits)
    if len(prompt) > 2000:
        await message.answer(
            texts.ERROR_INVALID_PROMPT.format(max_len=2000)
        )
        return

    # NSFW gate (if nsfw_mode is 'block')
    if settings.nsfw_mode == "block":
        if _looks_nsfw(prompt) and not _user_has_nsfw(message.from_user.id):
            await message.answer(texts.NSFW_BLOCKED)
            return

    # Get user settings
    user_settings_obj = get_user_settings_store().get(message.from_user.id)
    user_settings = UserGenSettings(
        user_id=message.from_user.id,
        model=user_settings_obj.model,
        aspect=user_settings_obj.aspect,
        steps=user_settings_obj.steps,
        seed=user_settings_obj.seed,
        negative=user_settings_obj.negative,
        force_mode=user_settings_obj.force_mode,
    )
    logger.info(
        "Generation request from user %d: model=%s, aspect=%s, prompt=%r",
        message.from_user.id,
        user_settings.model,
        user_settings.aspect,
        prompt[:200],
    )

    # Send initial status message (will be edited as we progress)
    status_msg = await message.answer(
        texts.GENERATION_STARTED.format(prompt=_escape_html(prompt))
    )

    # Define progress callback to edit the status message
    async def on_progress(stage: str, info: dict) -> None:
        try:
            if stage == "polishing":
                await status_msg.edit_text("⏳ <b>Улучшаю промпт...</b>")
            elif stage == "submitting":
                await status_msg.edit_text("📤 <b>Отправляю в ComfyUI...</b>")
            elif stage == "running":
                await status_msg.edit_text(
                    "🎨 <b>Генерирую...</b>\n\n"
                    f"<i>~{_estimate_seconds(user_settings.model, user_settings.steps)}с, "
                    f"обычно</i>"
                )
            elif stage == "downloading":
                await status_msg.edit_text("📥 <b>Загружаю результат...</b>")
            elif stage == "saving":
                await status_msg.edit_text("💾 <b>Сохраняю...</b>")
        except Exception:
            # edit_text can fail (e.g. message was deleted); don't break the pipeline
            logger.exception("progress_edit_failed", stage=stage)

    # Call orchestrator
    orchestrator = get_orchestrator()
    if orchestrator is None:
        # Should not happen in production, but guard for tests
        await status_msg.edit_text(texts.ERROR_INTERNAL)
        return

    outcome = await orchestrator.generate(
        user_id=message.from_user.id,
        raw_prompt=prompt,
        user_settings=user_settings,
        progress_callback=on_progress,
    )

    if not outcome.success:
        # Send categorized error message
        error_text = outcome.error or "Unknown error"
        emoji, friendly = categorize_error(error_text)
        await status_msg.edit_text(
            texts.GENERATION_FAILED.format(
                emoji=emoji, error=_escape_html(friendly)
            )
        )
        return

    # Send the photo with regen keyboard
    from aiogram.types import FSInputFile

    assert outcome.image_path is not None
    photo = FSInputFile(str(outcome.image_path), filename=outcome.image_path.name)

    # Build per-user caption with model/steps/resolution/mode/seed
    resolution = _get_resolution_label(user_settings.aspect)
    caption = _format_completion_caption(
        duration_sec=outcome.duration_sec or 0.0,
        mode=outcome.polished.mode if outcome.polished else "verbatim",
        was_polished=outcome.polished.was_polished if outcome.polished else False,
        model=user_settings.model,
        steps=user_settings.steps,
        resolution=resolution,
        seed=outcome.seed,
    )
    # Stash last prompt for regen callbacks
    set_last_prompt(message.from_user.id, prompt)

    await message.answer_photo(
        photo,
        caption=caption,
        reply_to_message_id=message.message_id,
        reply_markup=regen_keyboard(),
    )

    # Update the status message to show completion summary
    final_text = texts.GENERATION_COMPLETED.format(
        seconds=outcome.duration_sec or 0.0,
        seed=outcome.seed if outcome.seed is not None else "?",
    )
    try:
        await status_msg.edit_text(final_text)
    except Exception:
        logger.exception("final_edit_failed")


@router.message(Command("polish"))
async def cmd_polish(message: Message) -> None:
    """Force polished mode (always use LLM)."""
    if not is_whitelisted(message.from_user.id):
        await message.answer(texts.ERROR_NOT_WHITELISTED)
        return
    get_user_settings_store().update(message.from_user.id, force_mode="polished")
    await message.answer(texts.FORCE_POLISH_ON)


@router.message(Command("verbatim"))
async def cmd_verbatim(message: Message) -> None:
    """Force verbatim mode (never use LLM)."""
    if not is_whitelisted(message.from_user.id):
        await message.answer(texts.ERROR_NOT_WHITELISTED)
        return
    get_user_settings_store().update(message.from_user.id, force_mode="verbatim")
    await message.answer(texts.FORCE_VERBATIM_ON)


@router.message(Command("auto"))
async def cmd_auto(message: Message) -> None:
    """Reset to auto mode (let bot decide)."""
    if not is_whitelisted(message.from_user.id):
        await message.answer(texts.ERROR_NOT_WHITELISTED)
        return
    get_user_settings_store().update(message.from_user.id, force_mode=None)
    await message.answer(texts.FORCE_AUTO_ON)


@router.message(Command("mode"))
async def cmd_mode(message: Message) -> None:
    """Switch model: /mode flux1 | flux2."""
    if not is_whitelisted(message.from_user.id):
        await message.answer(texts.ERROR_NOT_WHITELISTED)
        return

    args = message.text.split(maxsplit=1)
    if len(args) < 2 or args[1].strip() not in ("flux1", "flux2"):
        await message.answer(
            "⚙️ <b>Выбор модели:</b>\n"
            "/mode flux1 — быстрая (fp8, ~30с)\n"
            "/mode flux2 — качественная (полная, ~60с)"
        )
        return

    new_model = args[1].strip()
    user_settings = get_user_settings_store().update(
        message.from_user.id, model=new_model
    )
    await message.answer(texts.MODEL_CHANGED.format(model=user_settings.model))


@router.message(Command("aspect"))
async def cmd_aspect(message: Message) -> None:
    """Switch aspect ratio: /aspect 1:1 | 3:4 | 4:3 | 9:16 | 16:9."""
    if not is_whitelisted(message.from_user.id):
        await message.answer(texts.ERROR_NOT_WHITELISTED)
        return

    args = message.text.split(maxsplit=1)
    valid = ("1:1", "3:4", "4:3", "9:16", "16:9")
    if len(args) < 2 or args[1].strip() not in valid:
        await message.answer(
            "⚙️ <b>Соотношение сторон:</b>\n"
            "/aspect 1:1 — квадрат\n"
            "/aspect 3:4 — портрет\n"
            "/aspect 4:3 — классика\n"
            "/aspect 9:16 — сторис\n"
            "/aspect 16:9 — широкий"
        )
        return

    new_aspect = args[1].strip()
    user_settings = get_user_settings_store().update(
        message.from_user.id, aspect=new_aspect
    )
    await message.answer(texts.ASPECT_CHANGED.format(aspect=user_settings.aspect))


@router.message(Command("steps"))
async def cmd_steps(message: Message, state: FSMContext) -> None:
    """Set generation steps: /steps 20 (or reply to bot prompt)."""
    if not is_whitelisted(message.from_user.id):
        await message.answer(texts.ERROR_NOT_WHITELISTED)
        return

    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.answer(
            "⚙️ <b>Шаги генерации:</b>\n"
            "Больше = качественнее, но дольше.\n"
            "Рекомендую: 20 (flux1) / 28 (flux2)\n\n"
            "Пример: <code>/steps 25</code>"
        )
        return

    try:
        new_steps = int(args[1].strip())
    except ValueError:
        await message.answer("⚠️ Шаги должны быть целым числом.")
        return

    if not (1 <= new_steps <= 100):
        await message.answer("⚠️ Шаги должны быть от 1 до 100.")
        return

    user_settings = get_user_settings_store().update(
        message.from_user.id, steps=new_steps
    )
    await state.clear()  # exit any state
    await message.answer(texts.STEPS_CHANGED.format(steps=user_settings.steps))


@router.message(Command("seed"))
async def cmd_seed(message: Message) -> None:
    """Set seed: /seed 12345 (use /seed random for random)."""
    if not is_whitelisted(message.from_user.id):
        await message.answer(texts.ERROR_NOT_WHITELISTED)
        return

    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        current = get_user_settings_store().get(message.from_user.id).seed
        current_str = "random" if current is None else str(current)
        await message.answer(
            f"⚙️ Текущий seed: <b>{current_str}</b>\n\n"
            "Пример: <code>/seed 12345</code>\n"
            "Сброс: <code>/seed random</code>"
        )
        return

    arg = args[1].strip().lower()
    if arg in ("random", "rand", "r", "0", "-1"):
        new_seed = None
    else:
        try:
            new_seed = int(arg)
        except ValueError:
            await message.answer("⚠️ Seed должен быть целым числом или 'random'.")
            return
        if not (0 <= new_seed <= 2**31 - 1):
            await message.answer("⚠️ Seed должен быть от 0 до 2147483647.")
            return

    user_settings = get_user_settings_store().update(
        message.from_user.id, seed=new_seed
    )
    seed_display = "random" if user_settings.seed is None else str(user_settings.seed)
    await message.answer(texts.SEED_CHANGED.format(seed=seed_display))


@router.message(Command("negative"))
async def cmd_negative(message: Message) -> None:
    """Set negative prompt: /negative ugly, blurry (or /negative clear)."""
    if not is_whitelisted(message.from_user.id):
        await message.answer(texts.ERROR_NOT_WHITELISTED)
        return

    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        current = get_user_settings_store().get(message.from_user.id).negative
        current_str = "<i>не задан</i>" if not current else f"<code>{current}</code>"
        await message.answer(
            f"⚙️ Текущий negative: {current_str}\n\n"
            "Пример: <code>/negative ugly, blurry, lowres</code>\n"
            "Сброс: <code>/negative clear</code>"
        )
        return

    arg = args[1].strip()
    if arg.lower() in ("clear", "none", "off", "reset"):
        new_negative = None
    else:
        new_negative = arg
        if len(new_negative) > 500:
            await message.answer("⚠️ Negative слишком длинный (макс 500 символов).")
            return

    user_settings = get_user_settings_store().update(
        message.from_user.id, negative=new_negative
    )
    if user_settings.negative:
        await message.answer(
            texts.NEGATIVE_CHANGED.format(negative=_escape_html(user_settings.negative))
        )
    else:
        await message.answer(texts.NEGATIVE_CLEARED)


@router.message(Command("nsfw"))
async def cmd_nsfw(message: Message) -> None:
    """Toggle NSFW mode for this user (with inline keyboard)."""
    if not is_whitelisted(message.from_user.id):
        await message.answer(texts.ERROR_NOT_WHITELISTED)
        return

    user_id = message.from_user.id
    conn = _open_db()
    try:
        repo = UsersRepository(conn)
        user = repo.get(user_id)
        if user is None:
            user = repo.upsert(
                user_id=user_id,
                username=message.from_user.username,
                first_name=message.from_user.first_name,
            )
        current_value = user.nsfw_enabled
    finally:
        conn.close()

    # Show current state with inline keyboard for toggle
    if current_value:
        text = texts.NSFW_TOGGLED_ON
    else:
        text = texts.NSFW_TOGGLED_OFF
    await message.answer(text, reply_markup=nsfw_keyboard(nsfw_enabled=current_value))


@router.callback_query(lambda c: c.data and c.data.startswith("nsfw:"))
async def cb_nsfw_toggle(callback: CallbackQuery) -> None:
    """Handle NSFW inline toggle button."""
    if not callback.from_user or not is_whitelisted(callback.from_user.id):
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return

    user_id = callback.from_user.id
    action = callback.data.split(":", 1)[1]  # "on" or "off"
    new_value = action == "on"

    conn = _open_db()
    try:
        repo = UsersRepository(conn)
        user = repo.get(user_id)
        if user is None:
            user = repo.upsert(
                user_id=user_id,
                username=callback.from_user.username,
                first_name=callback.from_user.first_name,
            )
        if user.nsfw_enabled != new_value:
            repo.set_nsfw_enabled(user_id, new_value)
    finally:
        conn.close()

    # Update message to reflect new state
    if new_value:
        text = texts.NSFW_TOGGLED_ON
    else:
        text = texts.NSFW_TOGGLED_OFF
    try:
        await callback.message.edit_text(text, reply_markup=nsfw_keyboard(nsfw_enabled=new_value))
    except Exception:
        logger.exception("nsfw_toggle_edit_failed")
    await callback.answer()


@router.callback_query(lambda c: c.data and c.data.startswith("regen:"))
async def cb_regen(callback: CallbackQuery) -> None:
    """Handle regen buttons (same/new seed/aspect)."""
    if not callback.from_user or not is_whitelisted(callback.from_user.id):
        await callback.answer("🚫 Нет доступа", show_alert=True)
        return

    user_id = callback.from_user.id
    action = callback.data.split(":", 1)[1]  # "same" | "new" | "aspect"

    last_prompt = get_last_prompt(user_id)
    if not last_prompt:
        await callback.answer("⚠️ Не нашёл последний промпт. Пришли новый.", show_alert=True)
        return

    # Adjust user_settings based on action
    user_settings_obj = get_user_settings_store().get(user_id)
    if action == "new":
        # Clear seed (random)
        user_settings_obj = get_user_settings_store().update(user_id, seed=None)
    elif action == "aspect":
        # Cycle through aspects
        aspects = ("1:1", "3:4", "4:3", "9:16", "16:9")
        current = user_settings_obj.aspect
        try:
            idx = aspects.index(current)
        except ValueError:
            idx = 0
        next_aspect = aspects[(idx + 1) % len(aspects)]
        user_settings_obj = get_user_settings_store().update(user_id, aspect=next_aspect)
        # Don't run generation — just notify
        await callback.answer(texts.ASPECT_CYCLED.format(aspect=next_aspect), show_alert=False)
        return
    # action == "same" → keep seed as-is

    user_settings = UserGenSettings(
        user_id=user_id,
        model=user_settings_obj.model,
        aspect=user_settings_obj.aspect,
        steps=user_settings_obj.steps,
        seed=user_settings_obj.seed,
        negative=user_settings_obj.negative,
        force_mode=user_settings_obj.force_mode,
    )

    # Acknowledge the button press (no alert — just spinner)
    await callback.answer("🔄 Генерирую...")

    # Send new status message (not edit, since original may be a photo)
    status_msg = await callback.message.answer(
        texts.GENERATION_STARTED.format(prompt=_escape_html(last_prompt[:200]))
    )

    async def on_progress(stage: str, info: dict) -> None:
        try:
            if stage == "polishing":
                await status_msg.edit_text("⏳ <b>Улучшаю промпт...</b>")
            elif stage == "submitting":
                await status_msg.edit_text("📤 <b>Отправляю в ComfyUI...</b>")
            elif stage == "running":
                await status_msg.edit_text(
                    "🎨 <b>Генерирую...</b>\n\n"
                    f"<i>~{_estimate_seconds(user_settings.model, user_settings.steps)}с, "
                    f"обычно</i>"
                )
            elif stage == "downloading":
                await status_msg.edit_text("📥 <b>Загружаю результат...</b>")
            elif stage == "saving":
                await status_msg.edit_text("💾 <b>Сохраняю...</b>")
        except Exception:
            logger.exception("regen_progress_edit_failed", stage=stage)

    orchestrator = get_orchestrator()
    if orchestrator is None:
        await status_msg.edit_text(texts.ERROR_INTERNAL)
        return

    outcome = await orchestrator.generate(
        user_id=user_id,
        raw_prompt=last_prompt,
        user_settings=user_settings,
        progress_callback=on_progress,
    )

    if not outcome.success:
        error_text = outcome.error or "Unknown error"
        emoji, friendly = categorize_error(error_text)
        await status_msg.edit_text(
            texts.GENERATION_FAILED.format(emoji=emoji, error=_escape_html(friendly))
        )
        return

    from aiogram.types import FSInputFile

    assert outcome.image_path is not None
    photo = FSInputFile(str(outcome.image_path), filename=outcome.image_path.name)
    resolution = _get_resolution_label(user_settings.aspect)
    caption = _format_completion_caption(
        duration_sec=outcome.duration_sec or 0.0,
        mode=outcome.polished.mode if outcome.polished else "verbatim",
        was_polished=outcome.polished.was_polished if outcome.polished else False,
        model=user_settings.model,
        steps=user_settings.steps,
        resolution=resolution,
        seed=outcome.seed,
    )
    await callback.message.answer_photo(
        photo,
        caption=caption,
        reply_markup=regen_keyboard(),
    )
    try:
        await status_msg.delete()
    except Exception:
        pass


@router.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    """Show user stats."""
    if not is_whitelisted(message.from_user.id):
        await message.answer(texts.ERROR_NOT_WHITELISTED)
        return

    user_id = message.from_user.id
    conn = _open_db()
    try:
        # Make sure user exists
        user = UsersRepository(conn).get(user_id)
        if user is None:
            await message.answer("ℹ️ У тебя пока нет генераций.")
            return

        gen_repo = GenerationsRepository(conn)
        total = gen_repo.count_for_user(user_id)
        stats_by_status = gen_repo.stats_summary(user_id)

        now = datetime.now().astimezone()
        last_hour = gen_repo.count_in_window(
            user_id, (now - timedelta(hours=1)).isoformat()
        )
        today = gen_repo.count_in_window(
            user_id, (now - timedelta(hours=24)).isoformat()
        )
    finally:
        conn.close()

    await message.answer(
        texts.STATS_TEXT.format(
            total=total,
            completed=stats_by_status.get("completed", 0),
            failed=stats_by_status.get("failed", 0),
            timeout=stats_by_status.get("timeout", 0),
            in_progress=stats_by_status.get("in_progress", 0),
            last_hour=last_hour,
            today=today,
        )
    )


@router.message(Command("history"))
async def cmd_history(message: Message) -> None:
    """Show recent generations for this user (newest first).

    Usage: ``/history`` (last 10) or ``/history N`` (last N, max 50).
    """
    if not is_whitelisted(message.from_user.id):
        await message.answer(texts.ERROR_NOT_WHITELISTED)
        return

    user_id = message.from_user.id
    args = (message.text or "").split(maxsplit=1)
    limit = _parse_history_arg(args[1] if len(args) > 1 else "")

    conn = _open_db()
    try:
        # Make sure user exists
        user = UsersRepository(conn).get(user_id)
        if user is None:
            await message.answer("ℹ️ У тебя пока нет генераций.")
            return
        gens = GenerationsRepository(conn).list_for_user(user_id, limit=limit)
    finally:
        conn.close()

    await message.answer(_format_history(gens, limit=limit))


# === Helpers ===

def _persist_user(message: Message) -> None:
    """Upsert user record on first contact."""
    conn = _open_db()
    try:
        UsersRepository(conn).upsert(
            user_id=message.from_user.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
    except Exception:
        logger.exception("Failed to persist user %d", message.from_user.id)
    finally:
        conn.close()


def _escape_html(text: str) -> str:
    """Escape HTML special characters for Telegram."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# === /history formatter & arg parser ===
# (Question #5 from audit: handler was missing, so we factored the testable
# bits into pure helpers — the handler itself is a thin wrapper.)

_HISTORY_DEFAULT_LIMIT = 10
_HISTORY_MAX_LIMIT = 50
_HISTORY_PROMPT_MAX_CHARS = 120
_HISTORY_MESSAGE_MAX_CHARS = 3800  # leave headroom under Telegram's 4096

_STATUS_MARKER = {
    "completed": "✅",
    "failed": "❌",
    "timeout": "⏱",
    "cancelled": "🚫",
    "in_progress": "⏳",
    "submitting": "⏳",
    "pending": "⏳",
}


def _parse_history_arg(text: str) -> int:
    """Parse the optional count argument from ``/history N``.

    Returns the default (10) for empty, invalid, non-positive, or out-of-range
    input. Clamps very large values to ``_HISTORY_MAX_LIMIT`` so the formatted
    message never blows past Telegram's message-size cap.
    """
    text = (text or "").strip()
    if not text:
        return _HISTORY_DEFAULT_LIMIT
    try:
        n = int(text)
    except ValueError:
        return _HISTORY_DEFAULT_LIMIT
    if n <= 0:
        return _HISTORY_DEFAULT_LIMIT
    return min(n, _HISTORY_MAX_LIMIT)


def _format_history(generations, limit: int = _HISTORY_DEFAULT_LIMIT) -> str:
    """Render a list of Generation rows as a user-facing history message.

    Output uses HTML so the result composes with the bot's default
    ParseMode.HTML. Long prompts are truncated to ``_HISTORY_PROMPT_MAX_CHARS``
    to keep the message short.
    """
    # Local import: handlers/__init__.py is large; defer until needed.
    from datetime import datetime

    from imagen.db.repository import Generation

    if not generations:
        return "📭 <b>История пуста.</b> Сгенерируй первую картинку!"

    rows = list(generations[:limit])
    lines: list[str] = ["📜 <b>Последние генерации</b> (новые сверху):", ""]
    for g in rows:
        marker = _STATUS_MARKER.get(g.status, "❔")
        # Compact timestamp: "17.06 13:45"
        try:
            ts = datetime.fromisoformat(g.created_at).strftime("%d.%m %H:%M")
        except (ValueError, TypeError):
            ts = "??.??"

        prompt = (g.final_prompt or "").strip()
        if len(prompt) > _HISTORY_PROMPT_MAX_CHARS:
            prompt = prompt[: _HISTORY_PROMPT_MAX_CHARS - 1] + "…"
        seed_part = f" · seed: <code>{g.seed}</code>" if g.seed is not None else ""
        lines.append(
            f"{marker} <b>#{g.id}</b> · {ts} · <i>{_escape_html(g.model)}</i>{seed_part}\n"
            f"    <code>{_escape_html(prompt)}</code>"
        )

    text = "\n".join(lines)
    if len(text) > _HISTORY_MESSAGE_MAX_CHARS:
        text = text[: _HISTORY_MESSAGE_MAX_CHARS - 1] + "…"
    return text


# Tiny keyword list for NSFW gate. In production we'd use a proper classifier.
_NSFW_KEYWORDS = frozenset(
    [
        "nsfw", "nude", "naked", "topless", "bottomless", "porn", "porno",
        "sex", "секс", "нюд", "голая", "голый", "голые", "порно",
    ]
)

# Pre-compiled word-boundary regex for NSFW keyword matching.
# Uses re.UNICODE so \b works correctly for Cyrillic keywords (e.g. "нюд",
# "голая") — Python's re treats Cyrillic letters as word characters by default.
# Sorting by length DESC ensures longer keywords win when overlapping
# (e.g. "bottomless" must match before "topless" or "less" — none of these
# actually overlap, but the principle keeps us safe if more are added).
_NSFW_PATTERN = re.compile(
    r"\b(?:" + "|".join(sorted(_NSFW_KEYWORDS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE | re.UNICODE,
)


def _looks_nsfw(prompt: str) -> bool:
    """Naive NSFW detection (keyword-based, English + Russian).

    Word-boundary match prevents false positives like:
      "Essex" / "Middlesex" / "Sussex" (would match substring "sex")
      "prude" / "denude" (would match substring "nude")
    """
    return _NSFW_PATTERN.search(prompt) is not None


def _user_has_nsfw(user_id: int) -> bool:
    """Check if user has NSFW enabled in DB."""
    conn = _open_db()
    try:
        user = UsersRepository(conn).get(user_id)
        return bool(user and user.nsfw_enabled)
    except Exception:
        logger.exception("Failed to check NSFW for user %d", user_id)
        return False
    finally:
        conn.close()


def _estimate_seconds(model: str, steps: int) -> int:
    """Estimate generation time in seconds for UX (rough heuristic).

    Heuristics per model (on RTX 5070 Ti):
    - flux1 (fp8):  ~1.5s per step
    - flux2 (full): ~2.5s per step
    - sdxl:         ~0.8s per step
    - other/unknown: assume flux2 (safe-ish default)

    A new model added here only needs an entry in ``_PER_STEP_SECONDS``
    (and ideally ``DEFAULT_STEPS`` for ``steps <= 0``).
    """
    per_step = _PER_STEP_SECONDS.get(model, _PER_STEP_SECONDS["flux2"])
    if steps <= 0:
        # Use model defaults
        steps = _DEFAULT_STEPS.get(model, 20)
    return int(per_step * steps)


# Per-model heuristics for the "estimated time" UX badge.
# Keep in sync with DEFAULT_PARAMS in imagen/comfyui/workflows/loader.py.
_PER_STEP_SECONDS: dict[str, float] = {
    "flux1": 1.5,
    "flux2": 2.5,
    "sdxl": 0.8,
}
_DEFAULT_STEPS: dict[str, int] = {
    "flux1": 20,
    "flux2": 28,
    "sdxl": 30,
}


def _format_completion_caption(
    *,
    duration_sec: float,
    mode: str,
    was_polished: bool,
    model: str = "flux1",
    steps: int = 0,
    resolution: str = "?",
    seed: int | None = None,
) -> str:
    """Build the caption for the delivered photo.

    Includes: time, mode badge, model, steps, resolution, seed.
    """
    mode_emoji = "✨" if was_polished else "📝"
    mode_text = "polished" if was_polished else "verbatim"
    # Use model default steps if user didn't override (steps == 0)
    steps_disp = steps if steps > 0 else (20 if model == "flux1" else 28)
    seed_part = f" • 🎲 seed: {seed}" if seed is not None else ""
    return (
        f"✅ <b>Готово!</b>\n"
        f"⏱ {duration_sec:.1f}с • {mode_emoji} {mode_text}\n"
        f"🎛 {model} • {steps_disp} steps • {resolution}{seed_part}"
    )


# Aspect → resolution (width × height), portrait/landscape
_ASPECT_RESOLUTIONS = {
    "1:1": "1024×1024",
    "3:4": "896×1152",
    "4:3": "1152×896",
    "9:16": "768×1344",
    "16:9": "1344×768",
}


def _get_resolution_label(aspect: str) -> str:
    """Get a human-readable resolution for an aspect ratio."""
    return _ASPECT_RESOLUTIONS.get(aspect, aspect)


# === Last-prompt storage for regen callbacks (Stage 7) ===
# In-memory per-bot dict: user_id -> last prompt text.
# Lost on bot restart. Good enough for MVP; can be moved to DB later.
_LAST_PROMPTS: dict[int, str] = {}


def get_last_prompt(user_id: int) -> str | None:
    """Get the last prompt the user successfully generated with."""
    return _LAST_PROMPTS.get(user_id)


def set_last_prompt(user_id: int, prompt: str) -> None:
    """Record the last prompt for regen callbacks."""
    _LAST_PROMPTS[user_id] = prompt
