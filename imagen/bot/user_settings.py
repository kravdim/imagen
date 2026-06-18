"""User settings: per-user preferences (model, aspect, steps, seed, negative).

Stored in-memory for MVP (lost on bot restart). Will be persisted in
generations table per-request in the orchestrator. This is just the
"current session defaults" that the user is configuring.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from imagen.config import settings


@dataclass(frozen=True)
class UserSettings:
    """Mutable user settings (frozen dataclass with `with_*` methods)."""

    user_id: int
    model: str = field(default_factory=lambda: settings.default_model)
    aspect: str = field(default_factory=lambda: settings.default_aspect)
    steps: int = 0  # 0 = use model default
    seed: int | None = None  # None = random
    negative: str | None = None
    force_mode: str | None = None  # 'verbatim' | 'polished' | None (auto)

    def with_model(self, model: str) -> UserSettings:
        return replace(self, model=model)

    def with_aspect(self, aspect: str) -> UserSettings:
        return replace(self, aspect=aspect)

    def with_steps(self, steps: int) -> UserSettings:
        return replace(self, steps=steps)

    def with_seed(self, seed: int | None) -> UserSettings:
        return replace(self, seed=seed)

    def with_negative(self, negative: str | None) -> UserSettings:
        return replace(self, negative=negative)

    def with_force_mode(self, force_mode: str | None) -> UserSettings:
        return replace(self, force_mode=force_mode)


class UserSettingsStore:
    """In-memory user settings store.

    For MVP we keep settings per-user in a dict. Lost on bot restart;
    will be persisted to DB in a later iteration if needed.
    """

    def __init__(self) -> None:
        self._store: dict[int, UserSettings] = {}

    def get(self, user_id: int) -> UserSettings:
        """Get current settings, creating defaults if missing."""
        if user_id not in self._store:
            self._store[user_id] = UserSettings(user_id=user_id)
        return self._store[user_id]

    def set(self, settings_obj: UserSettings) -> None:
        """Replace user's settings (whole object)."""
        self._store[settings_obj.user_id] = settings_obj

    def update(self, user_id: int, **kwargs) -> UserSettings:
        """Apply partial update via `with_*` methods and store."""
        current = self.get(user_id)
        for key, value in kwargs.items():
            method = getattr(current, f"with_{key}", None)
            if method is None:
                raise ValueError(f"Unknown settings key: {key}")
            current = method(value)
        self.set(current)
        return current


# === Singleton ===
_store: UserSettingsStore | None = None


def get_user_settings_store() -> UserSettingsStore:
    """Get or create global user settings store."""
    global _store
    if _store is None:
        _store = UserSettingsStore()
    return _store
