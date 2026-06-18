"""User-facing text templates (Russian).

Centralized so we can iterate on UX without hunting through handler code.
"""

from __future__ import annotations

from imagen.bot.access import get_whitelist_status

# === /start and /help ===

WELCOME = (
    "👋 <b>Привет! Я Alfa Image Bot</b>\n\n"
    "Генерирую изображения через ComfyUI + Flux.\n\n"
    "<b>Как пользоваться:</b>\n"
    "• Просто пришли промпт текстом — картинка придёт через ~30-90 сек\n"
    "• <code>/mode</code> — выбрать модель (flux1 / flux2)\n"
    "• <code>/aspect</code> — выбрать соотношение сторон\n"
    "• <code>/steps</code> — количество шагов (больше = качественнее, дольше)\n"
    "• <code>/seed</code> — фиксировать seed (повторяемость)\n"
    "• <code>/negative</code> — негативный промпт\n"
    "• <code>/cancel</code> — отменить текущую генерацию\n"
    "• <code>/stats</code> — статистика\n"
    "• <code>/nsfw</code> — включить/выключить NSFW режим\n"
    "• <code>/help</code> — эта справка\n\n"
    "{whitelist_status}\n"
    "⚙️ <b>Модель:</b> {model} • <b>Формат:</b> {aspect}\n\n"
    "<i>Совет: можно писать и простые промпты вроде \"кот на крыше\", "
    "и детальные с описанием света, камеры, стиля.</i>"
)

HELP = WELCOME  # same content for /help in MVP

# === Generation flow ===

GENERATION_STARTED = "🎨 <b>Генерирую...</b>\n\n<code>{prompt}</code>"
GENERATION_PROGRESS = "⏳ Этап {step}/{total}..."
GENERATION_COMPLETED = "✅ <b>Готово!</b>\n\n⏱ {seconds:.1f}с • 🎲 seed={seed}"
GENERATION_FAILED = "{emoji} <b>Ошибка:</b> {error}"
GENERATION_TIMEOUT = "⏰ <b>Таймаут:</b> генерация заняла больше {seconds:.0f}с"

# === Force mode (Stage 7) ===

FORCE_POLISH_ON = "✨ <b>Polished режим принудительно включён</b>\nКаждый промпт будет улучшен через LLM."
FORCE_VERBATIM_ON = "📝 <b>Verbatim режим принудительно включён</b>\nПромпты отправляются как есть, без LLM."
FORCE_AUTO_ON = "🤖 <b>Авто-режим</b>\nБот сам решает, улучшать промпт или нет."
FORCE_MODE_STATUS = "🎛 <b>Режим промпта:</b> {mode}"

# === Aspect cycling (regen callback) ===

ASPECT_CYCLED = "📐 <b>Формат:</b> {aspect}"

# === Settings ===

MODEL_CHANGED = "⚙️ Модель: <b>{model}</b>"
ASPECT_CHANGED = "⚙️ Формат: <b>{aspect}</b>"
STEPS_CHANGED = "⚙️ Шаги: <b>{steps}</b>"
SEED_CHANGED = "⚙️ Seed: <b>{seed}</b>"
NEGATIVE_CHANGED = "⚙️ Negative: <b>{negative}</b>"
NEGATIVE_CLEARED = "⚙️ Negative: <i>сброшен</i>"

# === NSFW ===

NSFW_TOGGLED_ON = "🔞 <b>NSFW режим включён</b>\nПромпты без ограничений."
NSFW_TOGGLED_OFF = "🔒 <b>NSFW режим выключен</b>"
NSFW_BLOCKED = "🚫 Этот промпт содержит NSFW-контент. Включи NSFW: /nsfw"

# === Stats ===

STATS_TEXT = (
    "📊 <b>Твоя статистика</b>\n\n"
    "Всего генераций: {total}\n"
    "✅ Успешных: {completed}\n"
    "❌ Ошибок: {failed}\n"
    "⏰ Таймаутов: {timeout}\n"
    "⏳ В процессе: {in_progress}\n\n"
    "За последний час: {last_hour}\n"
    "За сегодня: {today}"
)

# === Errors ===

ERROR_NOT_WHITELISTED = "🚫 У тебя нет доступа к боту."
ERROR_INTERNAL = "😔 Внутренняя ошибка. Попробуй ещё раз."
ERROR_INVALID_PROMPT = "⚠️ Промпт пустой или слишком длинный (макс {max_len} символов)."
ERROR_TOO_MANY_REQUESTS = "⏳ Слишком много запросов. Подожди немного."


def welcome_text() -> str:
    """Build the /start message with current settings."""
    from imagen.config import settings

    return WELCOME.format(
        whitelist_status=get_whitelist_status(),
        model=settings.default_model,
        aspect=settings.default_aspect,
    )


HELP_SHORT = (
    "👋 <b>Alfa Image Bot</b>\n\n"
    "Генерирую картинки через Flux + ComfyUI.\n"
    "Просто пришли промпт текстом!\n\n"
    "<b>Команды:</b>\n"
    "• <code>/mode</code> <i>flux1|flux2</i> — модель\n"
    "• <code>/aspect</code> <i>1:1|3:4|...</i> — формат\n"
    "• <code>/steps</code> <i>N</i> — шаги (1-100)\n"
    "• <code>/seed</code> <i>N|random</i> — seed\n"
    "• <code>/negative</code> <i>...</i> — негативный промпт\n"
    "• <code>/polish</code> / <code>/verbatim</code> / <code>/auto</code> — режим LLM\n"
    "• <code>/nsfw</code> — NSFW toggle\n"
    "• <code>/stats</code> — статистика\n"
    "• <code>/cancel</code> — отменить FSM\n\n"
    "⚙️ <b>Сейчас:</b> {model} • {aspect} • {mode_label}"
)


def help_short_text() -> str:
    """Build the /help short version (used with inline menu).

    Shows global defaults; per-user settings shown in /start.
    """
    from imagen.config import settings

    return HELP_SHORT.format(
        model=settings.default_model,
        aspect=settings.default_aspect,
        mode_label="авто",
    )
