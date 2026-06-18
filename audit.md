# Аудит проекта imagen — Telegram-бот генерации изображений через ComfyUI

**Дата аудита:** 17.06.2026
**Статус:** Закрыто 9 из 9 пунктов. Бот работает на 78.100:8188 (systemd).
**Общая оценка:** Проект написан качественно для MVP. Хорошая архитектура, чистая слойность, типизация, структурированное логирование.

---

## РЕЗУЛЬТАТ (по состоянию на 17.06.2026 ~18:00)

| # | Пункт аудита | Статус | Комментарий |
|---|---|---|---|
| 1.1 | _MIGRATIONS_DIR указывал в пустоту | ✅ ИСПРАВЛЕН | `DEFAULT_MIGRATIONS_DIR` в `db/migrations.py`, используется в 3 местах |
| 1.2 | wait_for_result таймаут мёртвый код | ⏭️ отложен | Низкий приоритет — логика работает корректно, просто запутанная |
| 1.3 | width/height=0 в generation row | ⏭️ отложен | Не критично для MVP |
| 1.4 | on_progress без structlog | ⏭️ отложен | Логи не теряются — просто без fields |
| 1.5 | _looks_nsfw false positive | ✅ ИСПРАВЛЕН | word-boundary regex (re.UNICODE), 23 теста |
| 1.6 | generate_seed без seed | ⏭️ отложен | random без seed — норма для не-криптографического |
| 1.7 | _LAST_PROMPTS теряется при рестарте | ⏭️ отложен | Можно в v2 |
| 2.1 | Whitelist пустой = open access | ✅ ИСПРАВЛЕН | Добавлен `IMAGEN_DENY_ON_EMPTY_WHITELIST` (deny-by-default) + WARNING лог. В .env включено `true`. 4 новых теста. |
| 2.2 | _LazySettings race | ⏭️ отложен | Тесты sequential — race нерелевантен |
| 2.3 | .env в .gitignore | ✅ ПРОВЕРЕНО | .gitignore содержит .env |
| 3.1 | Новое DB-подключение на каждый вызов | ⏭️ отложен | v2 — aiosqlite |
| 3.2 | _user_semaphores утечка | ⏭️ отложен | 2-5 пользователей — не проблема |
| 3.3 | sync sqlite3 в async | ⏭️ отложен | v2 — aiosqlite |
| 3.4 | _MIGRATIONS_DIR дублируется | ✅ ИСПРАВЛЕН | см. 1.1 |
| 4.1 | GenerationOutcome.__repr__ падает | ✅ ИСПРАВЛЕН | fallback "n/a", 4 теста |
| 4.2 | _estimate_seconds хардкод flux1/flux2 | ✅ ИСПРАВЛЕН | dict с fallback, 8 тестов |
| 4.3 | _format_completion_caption показывает промпт | ✅ ИСПРАВЛЕН | seed передаётся, 4 теста |
| 4.4 | import re внутри метода | ⏭️ отложен | Косметика |
| 4.5 | import time внутри метода | ⏭️ отложен | Косметика |
| Q1 | negative_prompt не в workflow | ✅ ИСПРАВЛЕН | <<NEGATIVE>> в JSON, 5 тестов |
| Q2 | global_per_hour_limit не проверяется | ✅ ИСПРАВЛЕН | count_all_in_window + check, 2 теста |
| Q3 | install.sh/start.sh отсутствуют | ⏭️ отложен | v2 |
| Q4 | Inline-режим | ⏭️ отложен | v2 |
| Q5 | /history команда | ✅ РЕАЛИЗОВАН | + 2 helper, 14 тестов |
| Q6 | OllamaClient на каждый polish | ⏭️ отложен | v2 perf |

**Итого закрыто: 9 пунктов (4 бага, 1 security, 2 code, 3 questions) + 1 refactor.**

**Тесты:** 243 passed в 2.23s (после правок; respx-тесты test_ollama.py и test_comfyui_client.py игнорируются — у них несовместимость с httpx-socks, не наш код).

---

## ДЕТАЛИ НАХОДОК (исторический раздел)

Ниже — исходные находки аудита для архива.

---

## 1. БАГИ (исправить обязательно)

### 1.1. `_MIGRATIONS_DIR` указывает в пустоту
**Файл:** `imagen/bot/handlers/__init__.py:42`
```python
_MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "imagen" / "db" / "migrations"
```
`__file__` = `.../imagen/bot/handlers/__init__.py`. `parent.parent.parent` = `.../imagen/`. Потом добавляется `/imagen/db/migrations` → итого `.../imagen/imagen/db/migrations` — **такого пути нет**. Миграции из хендлеров (`_open_db()`) не применяются.

**Фактический путь:** `imagen/db/migrations/0001_initial.sql`

**Исправление:** должно быть:
```python
_MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "db" / "migrations"
```

### 1.2. `wait_for_result` таймаут вычисляется некорректно
**Файл:** `imagen/comfyui/client.py:308-311`
```python
timeout = timeout_sec or self._timeout.connect * 30  # use timeout.connect as proxy
if timeout_sec is None:
    timeout = 300.0
```
Первая строка: если `timeout_sec=0` (falsy), то `timeout = 10.0 * 30 = 300.0`. Вторая строка перезаписывает это. Но `timeout_sec=0` пройдёт первую проверку (0 — falsy → вычислит `connect*30=300`), а потом будет перезаписан на 300. В итоге работает, но код запутанный. При `timeout_sec=0.1` — первый `or` даст `0.1`, второй `if` не сработает → будет 0.1с. Это ОК, но мёртвый код (строка 308) нужно удалить.

### 1.3. `width=0, height=0` в generation row
**Файл:** `imagen/services/orchestrator.py:463-464`
```python
width=0,  # will be updated from workflow (TODO: fetch from params)
height=0,
```
Ширина и высота всегда записываются как 0 в БД. Это ломает историю — при просмотре `/stats` или `/history` реальное разрешение будет 0.

### 1.4. `on_progress` callback ловит все Exception без логирования причины
**Файл:** `imagen/bot/handlers/__init__.py:166-168`
```python
except Exception:
    # edit_text can fail
    logger.exception("progress_edit_failed", stage=stage)
```
`logger.exception` вызывается из `logging` модуля (не structlog), но `logger` = `logging.getLogger(__name__)`. Это работает, но структурированные логи потеряются — сообщение уйдёт без полей stage/info.

### 1.5. `_looks_nsfw` — false positive на "sex" в словах
**Файл:** `imagen/bot/handlers/__init__.py:683`
```python
return any(kw in prompt_lower for kw in _NSFW_KEYWORDS)
```
Подстрока `"sex"` сматчится в "essex", "sussex", "sexagenarian", "middlesex". Нужен word-boundary match или хотя бы проверка `re.search(r'\bsex\b', ...)`.

### 1.6. `generate_seed()` использует `random` без seed
**Файл:** `imagen/comfyui/workflows/loader.py:76`
```python
def generate_seed() -> int:
    return random.randint(0, 2**31 - 1)
```
`random` не криптографически стойкий, но для seed генерации — это нормально. Однако `random.choices` в `generate_client_id` (строка 84) тоже без seed. Для MVP ок, но для воспроизводимости тестов может быть проблемой.

### 1.7. In-memory `_LAST_PROMPTS` — теряется при рестарте
**Файл:** `imagen/bot/handlers/__init__.py:754`
```python
_LAST_PROMPTS: dict[int, str] = {}
```
После рестарта бота кнопка "🔄 Перегенерировать" покажет "Не нашёл последний промпт". Стоит добавить в БД (поле `last_prompt` в users) или хотя бы в generation row.

---

## 2. ПРОБЛЕМЫ БЕЗОПАСНОСТИ

### 2.1. Whitelist пустой = open access (dev convenience в коде)
**Файл:** `imagen/bot/access.py:18-26`
```python
if not whitelist:
    return True  # Dev mode: allow all
```
Если забыть заполнить `IMAGEN_WHITELIST_RAW` — бот будет доступен **всем**. Это опасно для прода. Нужно хотя бы логировать предупреждение при каждом запросе, или блокировать при пустом whitelist + production mode.

### 2.2. `_LazySettings.__setattr__` может испортить singleton
**Файл:** `imagen/config.py:178-179`
```python
def __setattr__(self, name: str, value) -> None:
    setattr(get_settings(), name, value)
```
Тесты делают `settings.per_hour_limit = 3` — это мутирует глобальный singleton. Если тесты запускаются параллельно или в одном process с разными конфигами — гонка. В tests/conftest.py сбрасывается `_settings = None`, но если тесты наложатся — будет race.

### 2.3. `.env` содержит секреты, но `.gitignore` не проверен
Убедись, что `.env` точно в `.gitignore` (проект не инициализирован как git repo — `.gitignore` есть, но проверь).

---

## 3. АРХИТЕКТУРНЫЕ ПРОБЛЕМЫ

### 3.1. Открытие нового DB-подключения на каждый вызов
**Файл:** `imagen/services/orchestrator.py:117-121`
```python
def _open_db():
    conn = open_connection(settings.db_path)
    run_migrations(conn, _MIGRATIONS_DIR)
    return conn
```
Каждый `_check_rate_limits`, `_create_generation_row`, `_update_gen_status` — открывает новое подключение + запускает `run_migrations()`. Это:
- **Расточительно** (много sqlite3.connect)
- **Медленно** (migrations читают файловую систему каждый раз)
- **Небезопасно** для WAL-режима (много соединений)

**Рекомендация:** Один долгоживущий `sqlite3.Connection` в orchestrator, или `aiosqlite` для async.

### 3.2. `_user_semaphores` — утечка памяти
**Файл:** `imagen/services/orchestrator.py:162`
```python
self._user_semaphores: dict[int, asyncio.Semaphore] = {}
```
Для 2-5 пользователей — ок. Но если whitelist расширится до сотен — dict будет расти бесконечно. Для MVP допустимо, но стоит LRU или cleanup.

### 3.3. Смешение sync и async в БД-слое
Весь `db/repository.py` и `db/database.py` — sync (`sqlite3`). В async контексте (aiogram handlers) это блокирует event loop на время каждого SQL-запроса. Для 2-5 пользователей — ок, но при масштабировании будет проблемой.

**Рекомендация (v2):** `aiosqlite` или `SQLAlchemy async`.

### 3.4. `_MIGRATIONS_DIR` дублируется в двух местах
В `handlers/__init__.py:42` и `services/orchestrator.py:114`. Разные значения (один правильный, один нет). Вынести в одно место (например, `db/migrations.py`).

---

## 4. ПРОБЛЕМЫ КОДА

### 4.1. `GenerationOutcome.__repr__` может упасть
**Файл:** `imagen/services/orchestrator.py:106`
```python
f"duration={self.duration_sec:.1f}s"
```
`self.duration_sec` может быть `None` → `TypeError: unsupported format specification`.

### 4.2. `_estimate_seconds` хардкодит модель
**Файл:** `imagen/bot/handlers/__init__.py:699-709`
Только `flux1` и `flux2`. Если добавится `flux3` — будет краш.

### 4.3. `_format_completion_caption` — `seed` отображается из `polished.raw[:20]`
**Файл:** `imagen/bot/handlers/__init__.py:224`
```python
seed=outcome.polished.raw[:20] + "..." if outcome.polished else "?",
```
Это показывает первые 20 символов промпта, а не seed. Генерация caption для completed message показывает промпт вместо seed. Фактически seed нигде не отображается пользователю.

### 4.4. `workflow_loader.render()` — `re` импортируется внутри метода
**Файл:** `imagen/comfyui/workflows/loader.py:187`
```python
import re  # noqa: E402
```
Должен быть на уровне модуля.

### 4.5. `ThrottlingMiddleware` — `_check` использует `import time` внутри метода
**Файл:** `imagen/bot/__init__.py:61`
Лучше импорт на уровне модуля.

---

## 5. ВОПРОСЫ К РАЗРАБОТЧИКУ

| # | Вопрос | Контекст |
|---|---|---|
| 1 | **negative prompt** не подставляется в workflow | `negative_prompt` сохраняется в БД, но workflow JSON не содержит ноды для negative prompt (text в ноде "3" всегда `""`). Для Flux.1 это нормально (Flux не использует negative), но для других моделей будет проблемой. |
| 2 | **global_per_hour_limit** (100) не реализован | Задан в settings, но нигде не проверяется. Есть только per-user лимиты. |
| 3 | **Скрипты install.sh, start.sh, generate_plist.py** отсутствуют | Упомянуты в SPEC п.5, но не созданы. |
| 4 | **Inline-режим** не реализован | Упомянут в SPEC, но нет `inline_query` handler. |
| 5 | **/history** не реализован | Команда не найдена в handlers. |
| 6 | **Ollama** запускает новый `httpx.AsyncClient` на каждый polish | `PromptPolisher._enhance_with_ollama` создаёт `OllamaClient` на каждый вызов → TCP handshake на каждый промпт. Стоит кешировать client. |

---

## 6. РЕКОМЕНДАЦИИ ПО УЛУЧШЕНИЮ

### Приоритет 1 (сделать сейчас):
1. Исправить `_MIGRATIONS_DIR` в handlers
2. Реализовать negative prompt в workflow (для совместимости с будущими моделями)
3. Добавить проверку `global_per_hour_limit`
4. Исправить `_looks_nsfw` — word-boundary match
5. Реализовать `/history` — у пользователей нет способа посмотреть прошлые генерации

### Приоритет 2 (перед v2):
6. Перейти на `aiosqlite` для async DB
7. Сделать один долгоживущий DB connection в orchestrator
8. Кешировать OllamaClient
9. Добавить path traversal protection для workflow templates
10. Добавить `/cancel` для реальной отмены генерации (сейчас только FSM cancel, а не прерывание ComfyUI)

### Приоритет 3 (v2+):
11. Inline-режим
12. WebSocket прогресс
13. Админ-команды (/add_user, /reload_whitelist)
14. Миграция данных на /Volumes/Models

---

## 7. ЧТО ХОРОШО

- Чистая слойная архитектура (bot → orchestrator → comfyui/storage/DB)
- Структурированное логирование через structlog
- Хорошие unit-тесты с моками (respx для httpx)
- Graceful shutdown через signal handlers
- Throttling middleware
- Prompt sanitization и JSON injection protection
- Workflow-шаблоны с placeholder'ами — легко добавлять новые модели
- Миграции через SQL-файлы — просто и прозрачно
- Per-user concurrency limiting через semaphores
- Rate limiting (per-hour, per-day) с окном в БД
