# Техническое задание: Telegram-бот генерации изображений

**Проект:** `imagen` — мессенджер-бот для генерации изображений через ComfyUI
**Имя бота в Telegram:** `@Alfa_imagen_bot`
**Версия документа:** 1.0 (утверждено)
**Дата:** 14.06.2026
**Статус:** утверждено заказчиком, в разработку

---

## 1. Введение

### 1.1. Цель

Создать Telegram-бота (в перспективе — также MAX-бот), который по текстовому запросу пользователя генерирует качественные изображения с помощью удалённого сервера ComfyUI (Flux.1) и возвращает результат в чат.

### 1.2. Бизнес-задача

Личное использование + потенциально друзья / узкий круг пользователей. Не коммерческий продукт, не требует масштабирования до тысяч пользователей, но должен быть стабильным, удобным и расширяемым.

### 1.3. Охват версии 1.0 (MVP)

В версию 1.0 входит:
- Telegram-бот, работающий по протоколу Bot API в режиме **polling** (подтверждено, см. п. 17)
- Поддержка двух моделей: `flux1` (FP8, быстрый) и `flux2` (full precision, качественный)
- Text-to-image по промпту
- Inline-выбор модели, разрешения, шагов
- **Inline-режим** в любом чате: `@Alfa_imagen_bot <промпт>` → выбор модели → результат отправляется пользователю в личку
- Очередь запросов (один пользователь генерирует за раз — GPU общий)
- Базовые safety-ограничения: whitelist из 2-5 пользователей, лимит на количество генераций в час
- NSFW-режим: `allow` (см. п. 17, решение заказчика)
- Сохранение истории генераций (БД + файлы на подключённом диске)
- Логирование, конфигурация через `.env`

### 1.4. Не входит в MVP (out of scope)

Отложено на следующие версии:
- MAX-мессенджер
- Image-to-image, inpainting, ControlNet
- LoRA-меню (отложено, добавим при необходимости — см. п. 17)
- Midjourney-style пресеты и стилевые моды
- Автоматический перевод / расширение промптов LLM-ом
- Оплата / кредиты
- Админ-панель (управление через CLI + редактирование JSON)

---

## 2. Термины и сокращения

| Термин | Определение |
|---|---|
| **ComfyUI** | Графический/программный backend для Stable Diffusion / Flux с HTTP API |
| **Flux.1** | Семейство моделей генерации изображений от Black Forest Labs (dev / schnell / pro) |
| **flux1** | В контексте ТЗ: `flux1-dev-fp8.safetensors` — квантованная в FP8 версия `flux1-dev`, загружается как чекпойнт |
| **flux2** | В контексте ТЗ: `flux1-dev.safetensors` — полноразмерная версия, загружается через UNETLoader + DualCLIPLoader (t5xxl + clip_l) |
| **Workflow** | JSON-описание графа нод ComfyUI, подаваемое в `POST /prompt` |
| **prompt_id** | Идентификатор генерации, возвращаемый ComfyUI при постановке в очередь |
| **Whitelist** | Список `telegram_user_id`, которым разрешён доступ к боту (в MVP — 2-5 человек, см. п. 17) |
| **TPS** | Telegram Bot API Server |
| **Inline-режим** | Режим Telegram, в котором бот может обрабатывать запросы вида `@Alfa_imagen_bot <текст>` в любом чате и возвращать результаты, которые пользователь может отправить собеседнику (или бот отправит лично — в нашем случае второй вариант) |

---

## 3. Архитектура

### 3.1. Высокоуровневая схема

```
┌──────────────┐    HTTPS     ┌────────────────────┐    HTTP     ┌──────────────────┐
│   Telegram   │ ──────────► │   Bot (imagen)     │ ─────────► │  ComfyUI Server  │
│   Client     │ ◄────────── │  Mac Mini 78.15    │ ◄───────── │  192.168.78.100  │
└──────────────┘  Webhook /   │                    │  /prompt,  │  :8188           │
                 Polling      │  - aiogram 3       │  /history, │  GPU: RTX 5070Ti │
                              │  - asyncio         │  /view     │                  │
                              │  - SQLite/JSON     │            │  Models:         │
                              │  - .env            │            │  - flux1-dev-fp8 │
                              └────────────────────┘            │  - flux1-dev     │
                                       │                        │  - marina LoRA   │
                                       │ logs                   │  - NSFW LoRAs    │
                                       ▼                        └──────────────────┘
                              ┌──────────────────┐
                              │  ~/imagen/logs/  │
                              │  ~/imagen/data/  │
                              │  ~/imagen/out/   │
                              └──────────────────┘
```

### 3.2. Поток обработки запроса (happy path)

1. Пользователь шлёт текстовое сообщение боту в Telegram.
2. Бот валидирует: пользователь в whitelist, нет активной генерации у него, не превышен лимит в час.
3. Бот отправляет "🔄 Генерирую..." и сохраняет `chat_id`, `prompt`, выбранную модель.
4. Бот подставляет промпт в шаблон Workflow JSON (выбирает шаблон под модель: `flux1` или `flux2`).
5. Бот делает `POST http://192.168.78.100:8188/prompt` с JSON, получает `prompt_id`.
6. Бот поллит `GET /history/{prompt_id}` (каждые 2-3 сек, таймаут 5 минут).
7. По завершении бот забирает изображение через `GET /view?filename=...&type=output`.
8. Бот отправляет фото в Telegram как `InputFile` (multipart upload) или как URL (если ComfyUI раздаёт статику).
9. Бот сохраняет запись в историю (SQLite).
10. Бот шлёт "✅ Готово за X сек" с кнопками "🔁 Перегенерировать", "💾 Скачать" (последняя необязательна, см. п. 7.3).

### 3.3. Хосты и инфраструктура

| Компонент | Хост | IP | Учётка | Роль |
|---|---|---|---|---|
| Bot (imagen) | Mac Mini | 192.168.78.15 | moltbot (uid 501) | Принимает запросы, оркеструет |
| ComfyUI + GPU | Linux-машина | 192.168.78.100 | (см. там) | Инференс, хранит модели |
| Telegram | — | — | — | Транспорт пользователь↔бот |

> ⚠️ Сеть до 192.168.78.100 нестабильна для больших передач (известная проблема, ping ≈ 0.5 мс, но пропускная способность падает). Короткие HTTP-запросы/ответы с метаданными работают стабильно; передача готовых изображений тоже OK. Это нужно учитывать в таймаутах и retry-логике (см. п. 10).

---

## 4. Технологический стек

### 4.1. Язык и runtime

- **Python 3.12+** (стабильный async, актуальный до 2028)
- **uv** (или poetry) для менеджмента зависимостей и виртуального окружения — современная замена pip/pipenv, в 10-100x быстрее
- **asyncio** как основа — и aiogram, и HTTP-клиент будут async

### 4.2. Основные библиотеки

| Назначение | Библиотека | Версия | Зачем |
|---|---|---|---|
| Telegram-фреймворк | **aiogram** | 3.x | Современный async, FSM, middleware, отличная документация на русском |
| HTTP-клиент | **httpx** | 0.27+ | Async, поддержка HTTP/2, удобный API для polling |
| WebSocket (опционально) | **websockets** | 12+ | Real-time прогресс от ComfyUI (см. п. 8.4) |
| Конфигурация | **pydantic-settings** | 2.x | Типобезопасный `.env` |
| Логирование | **structlog** | 24+ | Структурированные JSON-логи |
| Хранилище истории | **SQLite** через **aiosqlite** | — | Нет внешних зависимостей, хватит для личного использования |
| Миграции БД | **alembic** или **yoyo-migrations** | — | По желанию разработчика, можно и без них для MVP |
| Тесты | **pytest** + **pytest-asyncio** | 8+ / 0.23+ | Unit + integration |
| Линт/формат | **ruff** | 0.4+ | Линтер + форматтер (замена flake8+black+isort) |

### 4.3. Polling vs Webhook для Telegram

- **Решение заказчика (см. п. 17):** используем **polling** для v1.0.
- Polling проще в развёртывании (не нужен белый IP и TLS), отлично работает для 2-5 пользователей.
- Webhook остаётся опциональной настройкой (`IMAGEN_USE_WEBHOOK=false|true`), но в MVP не тестируется и не рекомендуется.

---

## 5. Структура проекта

```
~/imagen/
├── SPEC.md                          # этот документ
├── README.md                        # инструкция запуска
├── pyproject.toml                   # uv/poetry конфиг
├── uv.lock                          # lock-файл
├── .env.example                     # шаблон env-переменных
├── .gitignore
├── .python-version                  # 3.12
│
├── imagen/
│   ├── __init__.py
│   ├── __main__.py                  # python -m imagen
│   ├── main.py                      # точка входа, инициализация бота
│   ├── config.py                    # pydantic-settings
│   ├── logging.py                   # structlog настройка
│   │
│   ├── bot/
│   │   ├── __init__.py
│   │   ├── handlers/
│   │   │   ├── __init__.py
│   │   │   ├── start.py             # /start, /help
│   │   │   ├── generate.py          # обработка текстового промпта
│   │   │   ├── settings.py          # /settings, /model, /aspect
│   │   │   ├── history.py           # /history
│   │   │   └── cancel.py            # /cancel
│   │   ├── middlewares/
│   │   │   ├── __init__.py
│   │   │   ├── auth.py              # проверка whitelist
│   │   │   ├── throttle.py          # rate limit
│   │   │   └── error.py             # глобальный обработчик ошибок
│   │   ├── keyboards/
│   │   │   ├── __init__.py
│   │   │   ├── inline.py            # inline-кнопки (модель, размер, перегенерация)
│   │   │   └── reply.py             # reply-клавиатуры (если нужны)
│   │   └── states.py                # FSM-состояния aiogram
│   │
│   ├── comfyui/
│   │   ├── __init__.py
│   │   ├── client.py                # async ComfyUI клиент (httpx)
│   │   ├── workflows/
│   │   │   ├── __init__.py
│   │   │   ├── flux1_fp8_t2i.json   # шаблон для flux1 (CheckpointLoader)
│   │   │   ├── flux2_full_t2i.json  # шаблон для flux2 (UNETLoader + DualCLIP)
│   │   │   └── loader.py            # загрузка + подстановка параметров
│   │   ├── prompts.py               # безопасная подстановка текста в JSON
│   │   └── exceptions.py            # ComfyUIError, TimeoutError, etc.
│   │
│   ├── db/
│   │   ├── __init__.py
│   │   ├── models.py                # SQLAlchemy/dataclass модели
│   │   ├── repository.py            # UserRepo, GenerationRepo
│   │   └── migrations.py            # инициализация схемы (CREATE TABLE IF NOT EXISTS)
│   │
│   ├── services/
│   │   ├── __init__.py
│   │   ├── generation.py            # бизнес-логика: prompt → image
│   │   ├── queue_manager.py         # глобальная очередь, lock на одного юзера
│   │   └── stats.py                 # счётчики для /stats
│   │
│   └── utils/
│       ├── __init__.py
│       ├── time.py                  # форматирование длительности
│       └── image.py                 # ресайз если нужно, конвертация
│
├── scripts/
│   ├── install.sh                   # uv sync + chmod для launchd
│   ├── start.sh                     # запуск в foreground для отладки
│   ├── generate_plist.py            # генерирует .plist для launchd
│   ├── healthcheck.sh               # проверка доступности ComfyUI + Telegram
│   └── db_init.sql                  # начальная схема SQLite
│
├── tests/
│   ├── conftest.py
│   ├── unit/
│   │   ├── test_comfyui_client.py
│   │   ├── test_workflow_loader.py
│   │   ├── test_queue_manager.py
│   │   └── test_handlers.py
│   └── integration/
│       ├── test_e2e_generate.py     # реальный запрос к тестовому ComfyUI
│       └── test_bot_polling.py
│
├── data/                            # gitignored, runtime-данные
│   ├── imagen.db                    # SQLite
│   ├── output/                      # локальный кэш сгенерированных картинок
│   └── workflows/                   # скомпилированные workflow (для отладки)
│
├── logs/                            # gitignored
│   ├── imagen.log                   # текущий лог (rotate)
│   └── imagen.log.1.gz              # архив
│
└── deploy/
    └── com.imagen.bot.plist         # launchd unit
```

---

## 6. Модели данных

### 6.1. SQLite: схема

```sql
-- users: те, кому разрешён доступ
CREATE TABLE IF NOT EXISTS users (
    telegram_id   INTEGER PRIMARY KEY,
    username      TEXT,
    full_name     TEXT,
    added_at      TEXT NOT NULL DEFAULT (datetime('now')),
    is_active     INTEGER NOT NULL DEFAULT 1,
    notes         TEXT
);

-- generations: история
CREATE TABLE IF NOT EXISTS generations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id     INTEGER NOT NULL,
    prompt          TEXT NOT NULL,
    model           TEXT NOT NULL CHECK (model IN ('flux1','flux2')),
    width           INTEGER NOT NULL,
    height          INTEGER NOT NULL,
    steps           INTEGER NOT NULL,
    cfg             REAL NOT NULL,
    sampler         TEXT NOT NULL,
    seed            INTEGER,
    comfy_prompt_id TEXT,
    status          TEXT NOT NULL CHECK (status IN ('queued','running','done','error','cancelled','timeout')),
    error_message   TEXT,
    output_filename TEXT,
    duration_sec    REAL,
    started_at      TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at     TEXT,
    FOREIGN KEY (telegram_id) REFERENCES users(telegram_id)
);

CREATE INDEX IF NOT EXISTS idx_gen_telegram ON generations(telegram_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_gen_status   ON generations(status);
```

### 6.2. Whitelist

- Загрузка из `.env`: `IMAGEN_WHITELIST=123456789,987654321,555555555`
- Или из отдельного файла `data/whitelist.txt` (по строке — telegram_id или @username)
- При старте бота — все telegram_id из `.env` / файла синхронизируются в таблицу `users` (INSERT OR IGNORE).
- Динамическое добавление: админ шлёт боту `/add_user 123456789` (только если `IMAGEN_ADMIN_ID` совпадает с telegram_id отправителя). Либо правка файла + `/reload_whitelist`.

### 6.3. Pydantic Settings (config.py)

```python
class Settings(BaseSettings):
    # Telegram
    telegram_bot_token: str
    telegram_admin_id: int          # кто может /add_user, /stats
    
    # ComfyUI
    comfyui_base_url: str = "http://192.168.78.100:8188"
    comfyui_timeout_sec: float = 300.0
    comfyui_poll_interval_sec: float = 2.0
    
    # Whitelist & limits
    whitelist: list[int] = []       # парсится из IMAGEN_WHITELIST
    per_user_concurrent: int = 1
    per_hour_limit: int = 30
    
    # Storage
    db_path: Path = Path("./data/imagen.db")
    output_dir: Path = Path("./data/output")
    log_dir: Path = Path("./logs")
    
    # Defaults
    default_model: Literal["flux1","flux2"] = "flux1"
    default_aspect: Literal["1:1","3:4","4:3","9:16","16:9"] = "1:1"
    
    model_config = SettingsConfigDict(env_prefix="IMAGEN_", env_file=".env")
```

---

## 7. Пользовательские сценарии и UX

### 7.1. Команды бота

| Команда | Описание |
|---|---|
| `/start` | Приветствие, краткая справка, показ текущих настроек (модель, лимит) |
| `/help` | Полная справка |
| `/model flux1\|flux2` | Выбор модели на сессию (до `/reset` или до конца чата) |
| `/aspect 1:1\|3:4\|4:3\|9:16\|16:9` | Выбор соотношения сторон |
| `/steps 4\|20\|28` | Количество шагов (4 для schnell-режима, 20-28 для dev) |
| `/history` | Последние 10 генераций пользователя (с превью, если файл ещё локально) |
| `/cancel` | Отменить текущую генерацию |
| `/settings` | Текущие параметры пользователя |
| `/reset` | Сбросить к дефолтам |
| `/stats` | Админская: сколько генераций, среднее время, ошибки |

### 7.1.1. Inline-режим (в любом чате)

Inline-режим включается через @BotFather командой `/setinline` (указать placeholder, например "промпт для картинки").

| Сценарий | Поведение |
|---|---|
| Пользователь пишет в **любом** чате: `@Alfa_imagen_bot sunset over mountains` | Бот показывает инлайн-результаты: 2-3 "статьи" с кнопкой "⚡ Сгенерировать (flux1/flux2)" и превью/эмодзи |
| Пользователь выбирает результат | Бот получает `ChosenInlineResult`, запускает генерацию |
| Генерация завершается | Бот **приватно** отправляет готовое фото в ЛС пользователю (через `sendPhoto` на `from.id`), а **не** в чат, откуда пришёл inline-запрос (приватность) |
| Генерация в процессе | Бот пишет в ЛС "⏳ Генерирую ваш inline-запрос 'sunset over mountains'..." |
| Ошибка | Бот пишет в ЛС "❌ Inline-генерация не удалась: <reason>" |

> Почему в ЛС, а не в исходный чат: результат — это фотография 1024×1024, отправлять её в чужой чат без явного подтверждения пользователя — плохая практика. Inline-режим в нашем случае = "заказ генерации", а не "поделиться картинкой". Если позже захотим шарить — добавим отдельную inline-кнопку "📤 Поделиться в чат".

### 7.2. Inline-кнопки

При отправке "🔄 Генерирую..." бот добавляет **inline**-клавиатуру:
- `❌ Отменить`

При отправке готового фото:
- `🔁 Перегенерировать` (тот же промпт + тот же seed, либо новый seed)
- `🎲 Новый seed` (тот же промпт, новый seed)
- `🖼 1:1` / `📱 9:16` / `📺 16:9` (быстрая смена соотношения + перегенерация)
- `💾 Скачать` (отдаёт файл как документ для удобного сохранения)

### 7.3. Сценарий: первый запуск

```
User:  /start
Bot:   👋 Привет! Я — imagen-бот. Генерирую картинки через Flux.1.
       
       ⚙️ Настройки по умолчанию:
       • Модель: flux1 (FP8, быстрая)
       • Разрешение: 1024×1024
       • Шаги: 20
       
       📝 Просто пришли мне промпт на любом языке (для лучшего
       качества пиши на английском). 
       
       💡 Команды: /help /model /aspect /steps /history /cancel
```

### 7.4. Сценарий: успешная генерация

```
User:  a beautiful sunset over mountains, cinematic
Bot:   ⏳ Принято. Генерирую «a beautiful sunset over mountains, cinematic» (flux1, 1024×1024, шагов 20). Это ~30 сек.
       [inline: ❌ Отменить]
       
       ... поллинг ...

Bot:   ✅ Готово за 28.4 сек. (seed 1234567)
       [фото]
       [inline: 🔁 Перегенерировать | 🎲 Новый seed | 🖼 1:1 | 📱 9:16 | 💾 Скачать]
```

### 7.5. Сценарий: ошибка / таймаут

```
Bot:   ❌ Ошибка генерации: ComfyUI timeout after 300s
       Попробуй уменьшить /steps или сменить /model flux1.
```

### 7.6. Сценарий: rate limit

```
User:  <30-й промпт за час>
Bot:   ⏸ Лимит: 30 генераций в час. Следующая станет доступна через ~12 мин.
```

### 7.7. Не-в-whitelist

```
User:  hello
Bot:   🚫 У вас нет доступа к этому боту. ID: 123456789. Обратитесь к администратору.
       (Бот НЕ блокирует пользователя и НЕ отвечает ничего, кроме как на /start)
```

### 7.8. Сценарий: inline-режим

```
[В любом групповом/личном чате]
User:  @Alfa_imagen_bot a beautiful sunset
       ⬆ Telegram показывает инлайн-результаты от бота:

       [⚡ Сгенерировать (flux1 — быстро)]
       [⚡ Сгенерировать (flux2 — качественно)]
       [🎨 Другой промпт]

User:  *тапает "flux1"*
       → Inline-результат отправляется в чат (как "выбранный" placeholder)

[В ЛС с ботом]
Bot:   ⏳ Принято: "a beautiful sunset" (flux1, 1024×1024)
       [❌ Отменить]
       
       ... ~30 сек спустя ...
       
Bot:   ✅ Готово за 28 сек
       [фото 1024×1024]
       [inline: 🔁 Перегенерировать | 🎲 Новый seed | 🖼 1:1 | 📱 9:16 | 💾 Скачать]
```

---

## 8. Интеграция с ComfyUI

### 8.1. Endpoint-ы, которые используются

| Метод | Путь | Назначение |
|---|---|---|
| `GET` | `/models/checkpoints` | Список чекпойнтов (для валидации) |
| `GET` | `/models/loras` | Список LoRA (для меню опционально) |
| `GET` | `/models/vae` | Список VAE (для валидации) |
| `POST` | `/prompt` | Постановка задачи в очередь |
| `GET` | `/history/{prompt_id}` | Получение результата |
| `GET` | `/queue` | Текущая очередь (для отладки и UI) |
| `GET` | `/view?filename=X&type=output` | Скачивание готового файла |
| `WS` | `/ws?clientId=...` | Real-time прогресс (опционально) |

### 8.2. Workflow-шаблоны

#### 8.2.1. `flux1_fp8_t2i.json` (для `flux1-dev-fp8.safetensors`)

Минимальный граф на нодах (формат ComfyUI API):
- `CheckpointLoaderSimple` → ckpt_name = `"flux1-dev-fp8.safetensors"`
- `CLIPTextEncode` (positive) → text = `<промпт пользователя>`
- `CLIPTextEncode` (negative) → text = `""` (Flux плохо реагирует на negative, но нода нужна)
- `EmptyLatentImage` → width × height
- `KSampler` → steps, cfg (1.0 для flux), sampler_name = `"euler"`, scheduler = `"simple"`, denoise = 1.0, seed
- `VAEDecode`
- `SaveImage` → filename_prefix = `"imagen/{telegram_id}/{timestamp}"`

> **Параметры по умолчанию для flux1:**
> - steps = 20, cfg = 1.0, sampler = euler, scheduler = simple, denoise = 1.0
> - width/height = 1024×1024 (для других соотношений — см. таблицу ниже)

#### 8.2.2. `flux2_full_t2i.json` (для `flux1-dev.safetensors` через UNET)

- `UNETLoader` → unet_name = `"flux1-dev.safetensors"`, weight_dtype = `"default"`
- `DualCLIPLoader` → clip_name1 = `"t5xxl_fp16.safetensors"`, clip_name2 = `"clip_l.safetensors"`, type = `"flux"`
- `VAELoader` → vae_name = `"flux-vae-bf16.safetensors"` (если не встроен в UNET)
- `CLIPTextEncode` (positive) → text = `<промпт>`
- `EmptyLatentImage` → 1024×1024
- `KSampler` → steps = 28, cfg = 1.0, sampler = `"dpmpp_2m"`, scheduler = `"karras"`, denoise = 1.0
- `VAEDecode`
- `SaveImage`

> **Параметры по умолчанию для flux2:**
> - steps = 28, cfg = 1.0, sampler = dpmpp_2m, scheduler = karras, denoise = 1.0
> - T5-XXL загружается отдельно — медленнее, но качество заметно выше

#### 8.2.3. Таблица разрешений

| Соотношение | Размер (px) | Use case |
|---|---|---|
| 1:1 | 1024×1024 | Универсальный |
| 3:4 | 896×1152 | Портрет |
| 4:3 | 1152×896 | Альбомная классика |
| 9:16 | 768×1344 | Сторис, мобильный |
| 16:9 | 1344×768 | Широкий, пейзаж |

> ⚠️ Размеры кратны 16 (требование большинства UNet-ов), не превышают ~1.5 MP (ограничение по VRAM на 78.100).

### 8.3. Подстановка параметров

Шаблон workflow — это JSON-файл с placeholders вида `{{PROMPT}}`, `{{WIDTH}}`, `{{HEIGHT}}`, `{{STEPS}}`, `{{SEED}}`, `{{FILENAME_PREFIX}}`.

Загрузчик (см. `comfyui/workflows/loader.py`):
1. Читает JSON-файл.
2. Экранирует пользовательский промпт (защита от JSON-injection).
3. Подставляет значения.
4. Возвращает готовый dict.

> ⚠️ Безопасность: промпт пользователя может содержать кавычки, переносы строк, спецсимволы. **Строго** через `json.dumps(text)` после санитизации (удаление управляющих символов кроме `\n`).

### 8.4. Polling vs WebSocket

**MVP — polling** (проще, достаточно):
```python
async def wait_for_result(prompt_id, timeout=300, interval=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        async with httpx.AsyncClient() as c:
            r = await c.get(f"{base}/history/{prompt_id}", timeout=10)
        data = r.json()
        if prompt_id in data:
            entry = data[prompt_id]
            if entry.get("status", {}).get("completed", False):
                return entry["outputs"]
        await asyncio.sleep(interval)
    raise ComfyUITimeoutError(...)
```

**Оптимизация v2 — WebSocket** (real-time прогресс + % индикатор "Генерирую 47%"):
- Подключение к `/ws?clientId={uuid}`.
- Слушать события `progress`, `executing`, `execution_success`, `execution_error`.
- Бот апдейтит одно и то же сообщение раз в 2-3 секунды с процентом.

> Для v1 достаточно polling. WebSocket — задача на v2.

### 8.5. Очередь и параллелизм

- У ComfyUI одна GPU → один инференс за раз.
- При отправке `/prompt` ComfyUI сам ставит в очередь.
- Бот **не** ограничивает количество одновременных постановок в очередь — этим занимается ComfyUI.
- Бот **ограничивает** количество **активных** генераций на пользователя (`per_user_concurrent=1`): если у юзера уже есть `status='running'`, новый промпт получит ответ "У тебя уже идёт генерация, дождись или нажми /cancel".
- Общая блокировка по юзеру реализуется через `asyncio.Lock` per-user (dict в `queue_manager.py`).

---

## 9. Безопасность и abuse protection

### 9.1. Авторизация

- Whitelist в `.env` / файле (п. 6.2).
- Все не-whitelisted пользователи игнорируются (но получают один ответ на `/start` с просьбой обратиться к админу).
- Telegram ID — единственный идентификатор; не доверяем username (его можно поменять).

### 9.2. Rate limits

- **Per-user concurrent:** 1 активная генерация (п. 8.5).
- **Per-user per-hour:** 30 (настраивается `IMAGEN_PER_HOUR_LIMIT`).
- **Per-user per-day:** 200 (опционально).
- **Глобальный per-hour:** 100 (защита GPU от перегрева при abuse).

### 9.3. Контент

- **NSFW-режим: `allow`** (решение заказчика, см. п. 17). Сервер имеет LoRAs `NsfwPovAllInOneLoraSdxl`, `sexylingeriev1` и `marina_flux_lora_v1`, но в MVP бот их **не применяет** через интерфейс (LoRA-меню отложено, п. 1.4). Если в будущем добавим — NSFW-LoRAs не блокируются.
- **Длина промпта:** ограничение 2000 символов (защита от prompt stuffing).
- **Sanitization:** экранирование JSON, удаление управляющих символов.
- **Логи:** промпт пользователя логируется **полностью** (для отладки), но в прод-логе можно маскировать (опция `IMAGEN_LOG_PROMPTS=hash|full|none`).

### 9.4. Секреты

- `.env` — в `.gitignore`.
- Telegram bot token, admin ID, пути — только через env.
- ComfyUI без авторизации (внутренняя сеть); если 78.100 публичный — добавить `IMAGEN_COMFYUI_TOKEN` и проксировать в ComfyUI через `--enable-cors-header=*` + `Authorization`.

---

## 10. Надёжность и обработка ошибок

### 10.1. Типичные сбои и реакция

| Сбой | Детекция | Реакция бота |
|---|---|---|
| ComfyUI недоступен (connection refused) | `httpx.ConnectError` | "❌ Сервер генерации недоступен. Попробуй позже." |
| ComfyUI timeout (>5 мин) | свой `ComfyUITimeoutError` | "❌ Превышено время ожидания. Попробуй /steps 4 или /model flux1." |
| ComfyUI вернул 400 (битый workflow) | HTTP 400 + body | "❌ Ошибка конфигурации модели. Сообщите админу. Код: <short hash>" |
| ComfyUI OOM (GPU) | строка "out of memory" в логе ComfyUI | "❌ GPU перегружен. Подожди 1-2 минуты и попробуй снова." |
| Telegram API down | `telegram.error.NetworkError` | Retry с exp backoff (3 попытки, 1/2/4 сек) |
| Telegram flood limit | `RetryAfter` | Автоматическое ожидание, потом retry |
| Сеть 78.100 нестабильна | `httpx.ReadTimeout` | Retry до 3 раз, иначе "❌ Нестабильная связь с сервером" |
| Диск переполнен | `OSError: No space left` на загрузке | "❌ Закончилось место. Админ уведомлён." + алерт админу в Telegram |

### 10.2. Retry-стратегия

- **HTTP-запросы к ComfyUI** — `tenacity` или свой декоратор: 3 попытки, exponential backoff 1/2/4 сек, только на сетевые ошибки.
- **Telegram** — aiogram встроенно делает retry, дополнительно не нужно.
- **Не ретраить** 4xx-ошибки (битый workflow, NSFW-блок).

### 10.3. Graceful degradation

- Если ComfyUI упал и не поднимается, бот **не** падает целиком — он продолжает принимать сообщения и говорить "сервер недоступен". При восстановлении — работает дальше.
- Если БД залочилась (SQLite locked) — retry до 5 раз с задержкой.

---

## 11. Конфигурация (`.env`)

```bash
# === Telegram ===
IMAGEN_TELEGRAM_BOT_TOKEN=123456:ABC-DEF...
IMAGEN_TELEGRAM_ADMIN_ID=155270571
IMAGEN_USE_WEBHOOK=false                  # MVP — polling

# === ComfyUI ===
IMAGEN_COMFYUI_BASE_URL=http://192.168.78.100:8188
IMAGEN_COMFYUI_TIMEOUT_SEC=300
IMAGEN_COMFYUI_POLL_INTERVAL_SEC=2.0

# === Whitelist & limits ===
# Comma-separated telegram user IDs (2-5 человек, см. п. 17)
IMAGEN_WHITELIST=155270571,123456789,987654321
IMAGEN_PER_USER_CONCURRENT=1
IMAGEN_PER_HOUR_LIMIT=30
IMAGEN_PER_DAY_LIMIT=200
IMAGEN_GLOBAL_PER_HOUR_LIMIT=100

# === Storage ===
# Временно на встроенном диске (см. п. 17.7). Миграция на /Volumes/Models — позже.
IMAGEN_DB_PATH=~/imagen-data/db/imagen.db
IMAGEN_OUTPUT_DIR=~/imagen-data/output
IMAGEN_LOG_DIR=~/imagen-data/logs
IMAGEN_WORKFLOWS_DIR=~/imagen-data/workflows
IMAGEN_CACHE_DIR=~/imagen-data/cache

# === Defaults ===
IMAGEN_DEFAULT_MODEL=flux1                # flux1 (быстрый) или flux2 (качественный)
IMAGEN_DEFAULT_ASPECT=1:1
IMAGEN_DEFAULT_STEPS_FLUX1=20
IMAGEN_DEFAULT_STEPS_FLUX2=28

# === Behavior ===
IMAGEN_NSFW_MODE=allow                   # allow|block|warn (зафиксировано: allow, п. 17)
IMAGEN_LOG_PROMPTS=full                  # full|hash|none
IMAGEN_LOG_LEVEL=INFO
```

Файл `.env.example` коммитится в репозиторий с пустыми/примерными значениями.

---

## 12. Развёртывание

### 12.1. Подготовка окружения

```bash
# 1. Установить uv (если нет)
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. Клонировать/создать проект
cd ~/imagen

# 3. Установить зависимости
uv sync

# 4. Скопировать и заполнить .env
cp .env.example .env
nano .env   # вписать токен, whitelist

# 5. Инициализировать БД (создастся автоматически при первом запуске)
# 6. Проверить доступность ComfyUI
python scripts/healthcheck.py
```

### 12.2. Запуск в foreground (для отладки)

```bash
uv run python -m imagen
```

### 12.3. Запуск как macOS service (launchd)

`~/Library/LaunchAgents/com.imagen.bot.plist`:
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
 "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
            <string>com.imagen.bot</string>
    <key>ProgramArguments</key>
            <array>
                    <string>/Users/moltbot/.local/bin/uv</string>
                    <string>run</string>
                    <string>--directory</string>
                    <string>/Users/moltbot/imagen</string>
                    <string>python</string>
                    <string>-m</string>
                    <string>imagen</string>
            </array>
    <key>RunAtLoad</key>
            <true/>
    <key>KeepAlive</key>
            <dict>
                    <key>SuccessfulExit</key>
                    <false/>
                    <key>Crashed</key>
                    <true/>
            </dict>
    <key>StandardOutPath</key>
            <string>/Users/moltbot/imagen/logs/launchd.out.log</string>
    <key>StandardErrorPath</key>
            <string>/Users/moltbot/imagen/logs/launchd.err.log</string>
    <key>WorkingDirectory</key>
            <string>/Users/moltbot/imagen</string>
    <key>EnvironmentVariables</key>
            <dict>
                    <key>PATH</key>
                    <string>/Users/moltbot/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
            </dict>
    <key>ThrottleInterval</key>
            <integer>10</integer>
</dict>
</plist>
```

> Поскольку у Mac Mini обычно нет активной GUI-сессии (агенты пользователя не запускаются без неё), предпочтительно использовать `/Library/LaunchDaemons/com.imagen.bot.plist` — system-level, работает всегда. Различие описано в `lumimaid-bot` skill.

Загрузка:
```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.imagen.bot.plist
# или
sudo launchctl bootstrap system /Library/LaunchDaemons/com.imagen.bot.plist
```

### 12.4. Логи и ротация

- `logs/imagen.log` — основной (через `loguru` или `structlog` + `logging.handlers.RotatingFileHandler`).
- Ротация: 50 MB × 5 архивов.
- Launchd stdout/stderr — отдельные файлы.

### 12.5. Обновление

```bash
cd ~/imagen
git pull                 # или изменения вручную
uv sync
launchctl kickstart -k gui/$(id -u)/com.imagen.bot
```

---

## 13. Логирование

### 13.1. Что логируется

- **INFO** — старт/стоп бота, успешные генерации (chat_id, prompt, model, duration, seed).
- **WARNING** — retry, flood control, медленный ComfyUI.
- **ERROR** — сбои генерации, NSFW-блок, конфигурационные ошибки.
- **DEBUG** — полный request/response ComfyUI (включается флагом).

### 13.2. Что НЕ логируется

- Telegram bot token.
- API-ключи ComfyUI (если появятся).
- Полный текст NSFW-промптов в проде (опция `IMAGEN_LOG_PROMPTS=hash`).

### 13.3. Формат

- Файл: `%(asctime)s [%(levelname)s] %(name)s: %(message)s` (человеко-читаемый).
- Stdout: JSON (для парсинга, если подключим promtail/loki позже).
- В dev-режиме — оба файла и консоль.

---

## 14. Тестирование

### 14.1. Unit-тесты

- `test_workflow_loader.py` — подстановка параметров, экранирование, edge cases (пустой промпт, спецсимволы, длинный промпт).
- `test_comfyui_client.py` — моки httpx: успешный ответ, 400, 500, timeout, retry.
- `test_queue_manager.py` — гонки, локи, несколько юзеров.
- `test_handlers.py` — все команды, валидация ввода, FSM-переходы.
- `test_db_repository.py` — CRUD операции, индексы.

### 14.2. Integration-тесты

- `test_e2e_generate.py` — реальный вызов тестового ComfyUI (с `pytest-skip` если сервер недоступен).
- `test_bot_polling.py` — мок Telegram Bot API + реальный бот в subprocess.

### 14.3. Ручные проверки перед релизом

- [ ] /start работает
- [ ] whitelist блокирует незнакомцев
- [ ] генерация с flux1 проходит за разумное время (<60 сек)
- [ ] генерация с flux2 проходит (<2 мин)
- [ ] /cancel останавливает активную генерацию
- [ ] /history показывает записи
- [ ] перезапуск ComfyUI не валит бота
- [ ] перезапуск бота не теряет состояние

---

## 15. Расширения (v2+)

| Фича | Сложность | Описание |
|---|---|---|
| **MAX-мессенджер** | M | Вынести в `imagen/messengers/` абстракцию `MessengerBackend` (методы `send_message`, `send_photo`, `edit_message`). Реализовать Telegram-адаптер (aiogram) и MAX-адаптер (REST API MAX). Конфиг бот-токенов в `.env`. |
| **WebSocket прогресс** | S | Заменить polling на WS, показывать "⏳ 47%" в реальном времени. |
| **Image-to-image** | M | Новый workflow, добавление картинки-референса + `denoise=0.5-0.8`. |
| **LoRA-меню** ⭐ | M | Inline-кнопка "🎨 Стили" — список LoRA с сервера, выбор стопится к промпту через `<lora:NAME:STRENGTH>`. Можно комбинировать (Marina + фотorealistic). Отложено по решению заказчика (п. 17.3), вернём при первой же потребности. |
| **Пресеты стилей** | S | Шаблоны "🎬 Cinematic", "📷 Photo", "🎨 Anime" с заранее заданными suffix-промптами и параметрами. |
| **Prompt-enhance LLM** | L | Ollama на 78.100 (qwen2.5-coder:7b или llama3.1:8b) — переписывает простой промпт в развёрнутый. |
| **Inline-шаринг в чат** | XS | Дополнительная кнопка "📤 Поделиться в чат" — отправляет готовое фото в чат, откуда пришёл inline-запрос. |
| **Web-интерфейс** | L | FastAPI + простая страница с галереей и формой промпта. |
| **Cron / scheduled prompts** | M | "Каждое утро присылай новую картинку по теме X". |

---

## 16. Этапы разработки (roadmap MVP)

| # | Этап | Трудозатраты | Результат |
|---|---|---|---|
| 1 | Скелет проекта, pyproject, uv, .env, конфиги, логирование | 2-3 ч | `uv run python -m imagen` стартует и пишет "started" |
| 2 | ComfyUI client + workflow loader + 2 шаблона JSON | 4-5 ч | Юнит-тесты зелёные, реальный POST возвращает prompt_id |
| 3 | SQLite + миграции + репозиторий | 2 ч | БД создаётся, CRUD работает |
| 4 | Базовый бот: /start, /help, приём промпта, генерация, отдача фото | 4-5 ч | Сквозной happy path |
| 5 | Whitelist, rate limit, /cancel, /history, FSM | 3-4 ч | Все сценарии из п. 7 |
| 6 | Inline-кнопки, /model, /aspect, /steps | 2-3 ч | UX-фичи |
| 7 | **Inline-режим** + `/setinline` инструкция + проверка пути к подключённому диску | 3-4 ч | Inline работает (п. 7.8) |
| 8 | launchd, скрипты установки, healthcheck, документация README | 2 ч | Бот стартует автозапуском |
| 9 | Полировка: тесты, edge cases, README | 3-4 ч | Готово к использованию |

**Итого MVP:** ~30-35 часов разработки.

> ⚠️ Этап 7 (inline) больше не блокируется хранилищем — есть временный путь `~/imagen-data/`. Но этап 8 (deploy) потребует финального решения по диску: 13 GB на встроенном хватит ненадолго. См. п. 17.7.

---

## 17. Принятые решения (зафиксировано 14.06.2026)

> Решения по ранее открытым вопросам. Утверждены заказчиком.

| # | Вопрос | Решение |
|---|---|---|
| 1 | NSFW-политика | `allow` — бот не блокирует NSFW-промпты (лимит на пользователей и ответственность на них) |
| 2 | Размер whitelist | 2-5 человек (загрузка из `.env`, см. п. 11) |
| 3 | LoRA-меню в MVP | Нет. Отложено, добавим позже при необходимости |
| 4 | Inline-режим | **Да, в MVP** (п. 7.1.1) |
| 5 | Polling vs Webhook | **Polling** для v1.0 |
| 6 | Имя бота | `@Alfa_imagen_bot` |
| 7 | Хранилище фото | **Временно** — локально на встроенном диске, в `~/imagen-data/` (см. ниже). Миграция на `/Volumes/Models` (256 GB, 105 GB свободно) — отложена до решения проблемы с зависшим Spotlight на внешнем диске |
| 8 | Размер очереди ComfyUI | Дефолт (5) |

### Уточнение к п. 7 (временное локальное хранилище)

> ⚠️ **Внимание: на встроенном диске всего ~13 GB свободно (94% заполнен, `/System/Volumes/Data`).** Этого хватит на ~4000-8000 PNG-картинок 1024×1024 (по 1.5-3 MB каждая). При активном использовании место закончится за 1-2 недели.
>
> **Решение принятое сейчас (14.06.26):** пишем в `~/imagen-data/` на встроенном диске, мигрируем позже.
>
> **При миграции на `/Volumes/Models/imagen-data/`** (когда Spotlight-блокировка будет снята):
> 1. Остановить бота
> 2. `rsync -a ~/imagen-data/ /Volumes/Models/imagen-data/`
> 3. Обновить `IMAGEN_OUTPUT_DIR` и связанные переменные в `.env`
> 4. Запустить бота
> 5. Удалить `~/imagen-data/` через неделю (страховка)
>
> **До миграции** в `.env`:
> ```
> IMAGEN_OUTPUT_DIR=~/imagen-data/output
> IMAGEN_LOG_DIR=~/imagen-data/logs
> IMAGEN_DB_PATH=~/imagen-data/db/imagen.db
> IMAGEN_WORKFLOWS_DIR=~/imagen-data/workflows
> IMAGEN_CACHE_DIR=~/imagen-data/cache
> ```

### Уточнение к п. 7 (исходная проблема с /Volumes/Models)

> На 14.06.26 при попытке использовать `/Volumes/Models` все I/O-операции (ls, du, mkdir, mdutil) **зависали на таймауте**. Диск при этом был смонтирован, и `df`/`diskutil info` отвечали нормально. Диагноз: Spotlight (`mdworker_shared`) заблокировал metadata lock на всём томе. Варианты разблокировки (отложены):
> 1. Физически отключить и подключить USB-кабель (сброс Spotlight-сессии)
> 2. Перезагрузить Mac Mini
> 3. Дождаться завершения индексации (часы)
> 4. Убить `mdworker_shared` для этого тома
>
> Когда проблема будет решена — зафиксировать решение и мигрировать данные.

---

## 18. Приложение А. Пример workflow JSON (flux1)

```json
{
  "1": {
    "class_type": "CheckpointLoaderSimple",
    "inputs": {"ckpt_name": "flux1-dev-fp8.safetensors"}
  },
  "2": {
    "class_type": "CLIPTextEncode",
    "inputs": {"text": "{{PROMPT}}", "clip": ["1", 1]}
  },
  "3": {
    "class_type": "CLIPTextEncode",
    "inputs": {"text": "", "clip": ["1", 1]}
  },
  "4": {
    "class_type": "EmptyLatentImage",
    "inputs": {"width": {{WIDTH}}, "height": {{HEIGHT}}, "batch_size": 1}
  },
  "5": {
    "class_type": "KSampler",
    "inputs": {
      "model": ["1", 0],
      "positive": ["2", 0],
      "negative": ["3", 0],
      "latent_image": ["4", 0],
      "seed": {{SEED}},
      "steps": {{STEPS}},
      "cfg": 1.0,
      "sampler_name": "euler",
      "scheduler": "simple",
      "denoise": 1.0
    }
  },
  "6": {
    "class_type": "VAEDecode",
    "inputs": {"samples": ["5", 0], "vae": ["1", 2]}
  },
  "7": {
    "class_type": "SaveImage",
    "inputs": {"images": ["6", 0], "filename_prefix": "{{FILENAME_PREFIX}}"}
  }
}
```

> После подстановки `{{...}}` loader.py сериализует dict в JSON и отправляет в ComfyUI. Никаких Jinja-шаблонов — обычный Python `str.replace` (или `string.Template`) с предварительным экранированием.

## 19. Приложение Б. Список всех ComfyUI нод, которые мы используем

| Нода | Где |
|---|---|
| `CheckpointLoaderSimple` | flux1 |
| `UNETLoader` | flux2 |
| `DualCLIPLoader` | flux2 |
| `VAELoader` | flux2 (если VAE не встроен в UNET) |
| `CLIPTextEncode` | оба |
| `EmptyLatentImage` | оба |
| `KSampler` | оба |
| `VAEDecode` | оба |
| `SaveImage` | оба |

> Если какие-то ноды отсутствуют (например, `DualCLIPLoader` устарел) — проверить актуальную версию ComfyUI на 78.100 и при необходимости использовать аналоги (например, `CLIPLoader` отдельно для t5 и clip_l).

---

## 20. Глоссарий проекта

- **imagen** — кодовое название проекта (от "image generation").
- **промпт** — текстовое описание желаемой картинки от пользователя.
- **генерация** — одна постановка задачи в ComfyUI + получение результата.
- **workflow** — JSON-граф нод ComfyUI.

---

*Конец документа v1.0 (утверждено 14.06.2026). Зафиксированы все 8 решений (п. 17). Один открытый блокер — путь к подключённому диску (п. 17.7) — будет уточнён перед этапом 7 roadmap. Можно начинать разработку.*
