# План реализации — Phase 1 (MVP)

Основа: `SPEC.md`. Работаем маленькими шагами, после каждого — короткое резюме.

## Принятые решения

- **Окружение:** Debian, Python 3.13, uv. Сервер, домен и nginx уже есть.
- **MCP в том же процессе, что и Django (ASGI).** Один uvicorn, тонкий ASGI-диспетчер: `/mcp` → FastMCP `streamable_http_app()`, остальное → Django ASGI.
  - Плюсы: один деплой и systemd-юнит, один код для auth, OAuth и MCP на одном origin, SQLite пишет один процесс.
  - Учесть: Django ASGI не обрабатывает lifespan → обёртка запускает `session_manager.run()` (или `stateless_http=True`); ORM из async-тулов — через `sync_to_async`.
  - Отклонено: отдельный процесс с `django.setup()` — два юнита, дублирование auth, конкурентная запись в SQLite.
- **Префикс ключа проекта генерируется автоматически:** последний сегмент slug, только буквы, верхний регистр, до 6 символов (`django-blog` → `BLOG`). При коллизии — добавить цифру (`BLOG2`). Редактируется в admin, пока у проекта нет записей.
- **Сервисный слой** `backlog/services.py` — единственное место бизнес-логики; MCP и UI только вызывают его.
- **OAuth для чат-коннектора — в конце** (шаг 8).
- **Phase 2 (ACP):** позже отдельная модель `AgentSession` (FK на Item). Сейчас в модель ничего не добавляем; `waiting_for_me` и `source_ref` уже есть.

## Шаги

### 0. Каркас проекта
- `uv init`, `pyproject.toml`: django, mcp, uvicorn, django-environ (или аналог); dev: pytest, pytest-django, ruff.
- Django-проект `config`, app `backlog`, настройки из env, `.env.example`, `.gitignore`.
- **Готово, когда:** `uv run manage.py check` проходит, `uv run pytest` запускается.

### 1. Модели, миграции, admin
- `Project`: name, slug (unique), key_prefix (unique, auto), next_number, description, color, archived, created_at, updated_at.
- `Item`: project FK, key (unique), number, title, summary, type, status, priority (null, 1–3), waiting_for_me, source, source_ref, position, created_at, updated_at, done_at.
  - `key` и `number` выдаются атомарно (`select_for_update` + `F("next_number")`).
  - `done_at` ставится/сбрасывается при смене статуса на/с `done`.
  - Индекс `(project, status, position)`.
- `Note`: item FK, text, author (`me`/`claude`), created_at.
- Admin для всех трёх.
- **Готово, когда:** миграции применяются, в admin можно создать проект и запись с ключом `XXX-1`.

### 2. Сервисный слой + тесты
- `create_project`, `list_projects`, `add_item`, `list_items`, `search_items` (icontains по title/summary; FTS5 — позже при необходимости), `get_item`, `update_item`, `add_note`, `move_item(key, status, position)`.
- Позиции: пересчёт внутри колонки при перемещении.
- **Готово, когда:** тесты покрывают генерацию ключей и префиксов, `done_at`, перемещение, поиск.

### 3. MCP-сервер
- FastMCP, 8 тулов из спеки поверх сервисов.
- Описания тулов: когда вызывать; `add_item` просит сначала вызвать `search_items`; `summary` должен быть понятен через две недели (почему, что обсуждали, решения).
- Ответы компактные (key, title, status, project); подробности — только `get_item`.
- `project` принимается по slug; ошибки — понятным текстом (например, список доступных slug).
- ASGI-диспетчер + lifespan.
- **Готово, когда:** MCP Inspector видит тулы и успешно их вызывает локально.

### 4. Bearer-токен для MCP
- Модель `ApiToken` (хеш, имя, created_at, last_used_at), management-команда `create_token`.
- Проверка заголовка `Authorization: Bearer …` в ASGI-слое перед MCP; без токена — 401.
- **Готово, когда:** `claude mcp add --transport http backlog http://localhost:8000/mcp --header "Authorization: Bearer …"` работает, Claude Code создаёт и читает записи.

### 5. Kanban UI
- Django-auth логин, все страницы под `login_required`.
- Доска: 5 колонок со счётчиками; карточка — полоса цвета проекта, key, title, иконка типа, источник.
- Сайдбар: «Ждёт тебя», проекты, «Все проекты»; фильтр по проекту.
- SortableJS → HTMX POST `move` (status + position) → сервис `move_item`.
- Детальная карточка: summary, заметки, редактирование, добавление заметки (author = `me`).
- Done: последние N, «ещё» подгружает остальное.
- Быстрое создание через «+».
- Мобильная вёрстка: колонки скроллятся горизонтально.
- **Готово, когда:** всё из раздела «Web-UI» спеки работает в браузере, включая телефонную ширину.

### 6. Тесты
- Модели, сервисы, MCP-тулы (in-memory клиент), auth MCP (401 без токена), основные view (логин обязателен, move).
- **Готово, когда:** `uv run pytest` и `uv run ruff check` зелёные.

### 7. Деплой
- systemd-юнит с uvicorn на unix-сокете или localhost-порту; env-файл вне репозитория.
- nginx: proxy на приложение, для `/mcp` — `proxy_buffering off`, увеличенные таймауты; static через nginx (`collectstatic`).
- HTTPS (certbot или существующий сертификат), `DEBUG=False`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, secure cookies.
- SQLite в WAL-режиме, ежедневный бэкап.
- Скрипт/инструкция обновления (pull, `uv sync`, migrate, collectstatic, restart).
- **Готово, когда:** UI доступен по HTTPS с логином, Claude Code работает с публичным `/mcp` по токену.

### 8. OAuth для чат-коннектора
- Сначала свериться с актуальной документацией claude.ai Custom Connectors и MCP Auth: нужна ли Dynamic Client Registration или достаточно вручную заданных client_id/secret.
- Django — authorization server: `django-oauth-toolkit` (authorization code + PKCE), `/.well-known/oauth-authorization-server`, при необходимости — эндпоинт DCR.
- MCP — resource server: `/.well-known/oauth-protected-resource`, `WWW-Authenticate` в 401, проверка OAuth-токена наряду с Bearer-токенами из шага 4.
- **Готово, когда:** коннектор добавлен в claude.ai, логин проходит, из чата (в т.ч. iOS) создаётся запись.

### 9. Интеграция
- Добавить строку про Backlog-MCP в глобальную `CLAUDE.md`.
- Короткий README: запуск локально, деплой, выпуск токена, подключение Claude Code и коннектора.
