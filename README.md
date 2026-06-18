# imagen

Telegram-бот для генерации изображений через ComfyUI (Flux.1).

**Документация:** [SPEC.md](./SPEC.md) — полное техническое задание.

## Краткое описание

- Бот: `@Alfa_imagen_bot` в Telegram
- Бэкенд: ComfyUI 192.168.78.100:8188 (Flux.1)
- Модели: `flux1` (FP8, быстрый), `flux2` (full precision, качественный)
- Пользователи: 2-5 человек (whitelist)
- NSFW: разрешён

## Быстрый старт

```bash
# 1. Установить зависимости
uv sync

# 2. Скопировать .env
cp .env.example .env
# Отредактировать: TELEGRAM_BOT_TOKEN, TELEGRAM_ADMIN_ID, WHITELIST

# 3. Запустить
uv run python -m imagen
```

## Структура

```
imagen/                # код
├── bot/               # aiogram хендлеры, FSM, клавиатуры
├── comfyui/           # клиент к ComfyUI, workflow-шаблоны
├── db/                # SQLite, репозиторий
├── services/          # бизнес-логика
└── utils/             # утилиты

scripts/               # вспомогательные скрипты (healthcheck, install)
tests/                 # unit + integration тесты
data/                  # runtime-данные (gitignored)
logs/                  # логи (gitignored)
```

## Разработка

```bash
# Линтер + формат
uv run ruff check .
uv run ruff format .

# Тесты
uv run pytest

# Проверка типов
uv run mypy imagen/
```

## Лицензия

Proprietary.
