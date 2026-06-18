"""Inline keyboards for bot UX (Stage 7).

Centralized so handlers don't need to know about button layouts.
All keyboards are built fresh per call (no shared mutable state).
"""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

# Callback data constants (stable string identifiers, never display)
CB_REGEN_SAME = "regen:same"  # rerun with same prompt + same seed
CB_REGEN_NEW = "regen:new"  # rerun with same prompt + new random seed
CB_REGEN_ASPECT = "regen:aspect"  # rerun with same prompt + cycle aspect
CB_NSFW_ON = "nsfw:on"
CB_NSFW_OFF = "nsfw:off"
CB_HELP_COMMANDS = "help:commands"
CB_HELP_MODES = "help:modes"


def regen_keyboard() -> InlineKeyboardMarkup:
    """Inline keyboard shown after a successful generation.

    Buttons:
    - 🔄 Same — rerun with same prompt and same seed (deterministic repeat)
    - 🎲 New — rerun with same prompt but new random seed
    - 📐 Aspect — cycle through aspect ratios (handler-side state)

    All callbacks are 'regen:<action>'. Handler dispatches.
    """
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔄 Тот же", callback_data=CB_REGEN_SAME),
                InlineKeyboardButton(text="🎲 Новый seed", callback_data=CB_REGEN_NEW),
            ],
            [
                InlineKeyboardButton(text="📐 Сменить формат", callback_data=CB_REGEN_ASPECT),
            ],
        ]
    )


def nsfw_keyboard(*, nsfw_enabled: bool) -> InlineKeyboardMarkup:
    """Inline keyboard for /nsfw command.

    The other-state button is shown (so user can toggle to it).
    """
    if nsfw_enabled:
        # Currently ON — show "turn off" button
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🔒 Выключить NSFW", callback_data=CB_NSFW_OFF)],
            ]
        )
    # Currently OFF — show "turn on" button
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔞 Включить NSFW", callback_data=CB_NSFW_ON)],
        ]
    )


def help_menu_keyboard() -> InlineKeyboardMarkup:
    """Main menu keyboard shown with /help / /start.

    Two sections: basic commands and mode commands.
    """
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📖 Все команды", callback_data=CB_HELP_COMMANDS),
            ],
            [
                InlineKeyboardButton(text="🎨 Режимы моделей", callback_data=CB_HELP_MODES),
            ],
        ]
    )
