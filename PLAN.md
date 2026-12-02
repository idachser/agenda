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

#### Подплан шага 0

Версии на 2026-11-24 (PyPI): Django 6.1.3 (последняя) / 5.2 LTS, mcp 2.3.0, uvicorn 0.54.0, django-environ 0.14.0, pytest-django 4.14.0, ruff 0.17.6; uv 0.8.11.

1. **uv-проект.** `uv init --bare`, `.python-version` = 3.13, `requires-python = ">=3.13"`, `[tool.uv] package = false` (это приложение, не библиотека). `uv.lock` коммитим, на сервере — `uv sync --frozen`.
   - Зависимости: `django~=6.1.0` (последняя ветка; обновляться до 6.2 LTS, когда выйдет), `django-environ`, `uvicorn[standard]`. `mcp` добавим в шаге 3 — у него мажорная версия 2.x, API проверим там.
   - Dev-группа: `pytest`, `pytest-django`, `ruff`.
2. **Структура (плоская, без `src/`):**
   ```
   manage.py
   config/        settings.py, urls.py, asgi.py, test_settings.py
   backlog/       apps.py, models.py, admin.py, views.py, urls.py, migrations/, tests/
   templates/  static/
   ```
   Каркас генерируем штатными `startproject`/`startapp` во временной папке и переносим в репозиторий нужные файлы: стандартный boilerplate сохраняется, а `wsgi.py` и `tests.py` в репозиторий не попадают. Вместо `tests.py` — пакет `backlog/tests/`.
3. **Настройки — один `config/settings.py`, всё из env** через django-environ:
   - *(заменено 2026-12-01: `.env` в корне, см. дополнение к шагу 7)* Env-файл читается, только если задан `AGENDA_ENV_FILE` (локально — файл вне репозитория, например в `~/.config/agenda/`); на сервере переменные приходят из systemd `EnvironmentFile`.
   - `SECRET_KEY` обязателен (нет значения → ошибка при старте), `DEBUG` по умолчанию `False`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` — списки из env.
   - `DATABASE_URL`: по умолчанию `sqlite:///<BASE_DIR>/db.sqlite3` только при `DEBUG=True`; иначе обязателен (в продакшне база лежит в каталоге данных, например `/var/lib/agenda/`, а не рядом с кодом).
   - Security-настройки не завязаны на `DEBUG`: `SECURE_PROXY_SSL_HEADER`, secure cookies, HSTS — отдельные env-переменные, по умолчанию выключены; значения для продакшна выставим в шаге 7.
   - `TEMPLATES["DIRS"] = [BASE_DIR / "templates"]`, `STATIC_URL`, `STATIC_ROOT` (из env, по умолчанию `BASE_DIR / "staticfiles"`), `STATICFILES_DIRS = [BASE_DIR / "static"]`, `DEFAULT_AUTO_FIELD = BigAutoField`, маршрут `admin/`.
   - `LANGUAGE_CODE` / `TIME_ZONE` из env, по умолчанию `en-us` / `Europe/Berlin`.
   - `config/test_settings.py`: выставляет тестовые значения env (`SECRET_KEY`, `DEBUG`) и импортирует `settings`, чтобы тесты и проверки не зависели от env-файла.
4. **`.env.example`** — все переменные с комментариями, без реальных значений. **`.gitignore`**: `.venv/`, `__pycache__/`, `db.sqlite3*`, `staticfiles/`, `.env*` кроме `.env.example`, `.pytest_cache/`, `.ruff_cache/`.
5. **Инструменты:**
   - ruff: `line-length = 100`, `target-version = "py313"`, правила `E, F, I, UP, B, DJ`, исключение `migrations/`.
   - pytest: `DJANGO_SETTINGS_MODULE = "config.test_settings"`, `testpaths = ["backlog"]`.
   - Smoke-тест: страница логина admin отвечает 200.
6. **Обновить `CLAUDE.md`** (раздел Commands — фактические команды).

**Проверка (агент):** `DJANGO_SETTINGS_MODULE=config.test_settings uv run manage.py check`, `uv run pytest`, `uv run ruff check`, `uv run ruff format --check`.
**Проверка (пользователь, вручную):** *(заменено 2026-12-01: `.env` в корне)* создать env-файл по `.env.example` и запустить `AGENDA_ENV_FILE=<путь> uv run manage.py runserver`.

**Коммиты:** (1) uv-проект и зависимости; (2) Django-проект, app `backlog`, настройки из env, `.env.example`, `.gitignore`; (3) ruff/pytest-конфиг и smoke-тест; (4) обновление `CLAUDE.md`.

### 1. Модели, миграции, admin
- `Project`: name, slug (unique), key_prefix (unique, auto), next_number, description, color, archived, created_at, updated_at.
- `Item`: project FK, key (unique), number, title, summary, type, status, priority (null, 1–3), waiting_for_me, source, source_ref, position, created_at, updated_at, done_at.
  - `key` и `number` выдаются атомарно (`select_for_update` + `F("next_number")`).
  - `done_at` ставится/сбрасывается при смене статуса на/с `done`.
  - Индекс `(project, status, position)`.
- `Note`: item FK, text, author (`me`/`claude`), created_at.
- Admin для всех трёх.
- **Готово, когда:** миграции применяются, в admin можно создать проект и запись с ключом `XXX-1`.

#### Подплан шага 1

**Где живут инварианты.** Граница записи — сервисы (шаг 2); admin — только для отладки. В модели остаётся то, что нужно и для admin/shell и что дёшево: вывод `key_prefix`, выдача `number`/`key`, `done_at` в `save()`. `save()` не вызывает `clean()`, а `QuerySet.update()`/`bulk_*` обходят и `save()`, поэтому то, что можно, страхуем констрейнтами БД, а `clean()`/readonly в admin — лишь удобство UI, а не гарантия. Логика вывода префикса — чистая функция в `backlog/keys.py`, чтобы её тестировать без БД.

1. **Choices** (`TextChoices` в `models.py`): `ItemType` (idea, feature, bug, task), `Status` (backlog, ready, running, review, done), `Source` (chat, claude_code, ui), `Author` (me, claude). `Priority` — `IntegerChoices`: 1 = high, 2 = medium, 3 = low.
2. **`Project`:**
   - `name` (CharField 100), `slug` (SlugField 50, unique), `key_prefix` (CharField 8, unique, `blank=True` в форме — пустое значение заполняется в `save()`; валидатор `^[A-Z]+[0-9]*$`), `next_number` (PositiveIntegerField, default 1, не редактируется), `description` (TextField, blank), `color` (CharField 7, валидатор `^#[0-9a-fA-F]{6}$`, default `#6b7280`), `archived` (bool, default False, db_index), `created_at` / `updated_at`.
   - `Meta.ordering = ["name"]`, `__str__` → name.
   - `save()`: если `key_prefix` пуст — `derive_key_prefix(slug, taken)`.
   - `clean()`: запрет смены `key_prefix`, если у проекта уже есть записи (сравнение с значением в БД). Гонку «проверили — параллельно создали запись» не закрываем: пользователь один.
   - Констрейнты: `next_number >= 1`.
3. **`keys.derive_key_prefix(slug, is_taken)`:** последний сегмент slug → только буквы → upper → `[:6]`. Если букв нет — буквы из всего slug, если и там нет — `P`. При коллизии — суффикс `2`, `3`, … (`BLOG`, `BLOG2`); основа обрезается так, чтобы `основа + суффикс` влезали в 8 символов. Гонка двух одновременных `create_project` с одинаковым префиксом ловится unique-констрейнтом → `IntegrityError`; для однопользовательской системы ретрай не делаем.
4. **`Item`:**
   - `project` (FK, `on_delete=PROTECT`, `related_name="items"` — удаление проекта с записями запрещено, для этого есть `archived`), `number` (PositiveIntegerField, editable=False, ≥ 1), `key` (CharField 20, unique, editable=False), `title` (CharField 200), `summary` (TextField, blank), `type`, `status` (default backlog), `priority` (PositiveSmallIntegerField, null, choices), `waiting_for_me` (bool, default False), `source` (default ui), `source_ref` (CharField 500, blank), `position` (PositiveIntegerField, default 0; порядок внутри **колонки статуса по всем проектам** — основная доска «Все проекты»; на доске с фильтром по проекту шаг 2/5 вычисляет позицию относительно соседних карточек; плотность/нумерацию и вставку новой записи определяет `move_item`/`add_item` в шаге 2), `created_at`, `updated_at`, `done_at` (null, editable=False).
   - `Meta`: `UniqueConstraint(project, number)`; `CheckConstraint`: `number >= 1`, priority ∈ {1,2,3} или NULL, `type`/`status`/`source` ∈ choices, `done_at IS NOT NULL` ⇔ `status = done`; индекс `(status, position)` (колонка доски) и `(project, status)` (фильтр); `ordering = ["status", "position", "id"]`.
   - `save()` для новой записи (`_state.adding`) в `transaction.atomic()`: сначала `Project.objects.filter(pk=…).update(next_number=F("next_number") + 1)`, потом чтение нового значения → `number = next_number - 1`, `key = f"{prefix}-{number}"`. Именно update-then-read (а не `select_for_update` + read): на SQLite `select_for_update` — no-op, а UPDATE первым сразу берёт write-lock, так что выдача атомарна и на SQLite, и на Postgres. Номера не переиспользуются после удаления записи.
   - `save()` всегда: `status == done` и (`done_at is None` или запись новая) → `now()` (время системное, переданное при создании игнорируется); `status != done` → `done_at = None`. Если передан `update_fields` со `status`, в него добавляется `done_at`. Обход через `update()` ловит check-констрейнт.
   - Смена `project` у существующей записи запрещена (`clean()`), иначе ключ разойдётся с проектом.
   - `__str__` → `"{key} {title}"`.
5. **`Note`:** `item` (FK, CASCADE, `related_name="notes"`), `text` (TextField), `author` (default me, check ∈ choices), `created_at`; `ordering = ["created_at", "id"]`.
6. **SQLite: `transaction_mode="IMMEDIATE"` и `timeout=20`** в `OPTIONS`, если движок sqlite (в `settings.py`). Admin-POST открывает транзакцию и сначала читает; в режиме DEFERRED параллельная запись из MCP даёт `database is locked` сразу, а с IMMEDIATE транзакция ждёт write-lock до таймаута. Ретраи не делаем. WAL — шаг 7.
7. **Admin:**
   - `ProjectAdmin`: list_display name, slug, key_prefix, archived; `prepopulated_fields = {"slug": ("name",)}`; `next_number` readonly; `key_prefix` readonly, если у проекта есть записи (`get_readonly_fields`).
   - `ItemAdmin`: list_display key, title, project, type, status, priority, waiting_for_me, source, updated_at; list_filter project, status, type, source, waiting_for_me; search по key/title/summary; readonly key, number, done_at, created_at, updated_at; `project` readonly при редактировании; `NoteInline` (TabularInline).
   - `NoteAdmin`: list_display item, author, created_at.
8. **Миграция** `0001_initial` через `makemigrations`.
9. **Тесты** (`backlog/tests/test_models.py`, `test_keys.py`):
   - `derive_key_prefix`: `django-blog` → `BLOG`, `agenda` → `AGENDA`, длинный сегмент обрезается до 6, сегмент из цифр (`project-2024`) → берёт буквы из slug, коллизии → `BLOG2`, `BLOG3`.
   - Ключи: первые записи проекта `BLOG-1`, `BLOG-2`; у двух проектов независимые номера; после удаления записи номер не переиспользуется.
   - `done_at`: ставится при `done`, не перезаписывается при повторном сохранении, сбрасывается при уходе из `done`, пишется при `save(update_fields=["status"])`; `update(status="done")` без `done_at` → `IntegrityError`.
   - Префикс: при 100+ коллизиях длина ≤ 8.
   - `clean()`: смена `key_prefix` при наличии записей и смена `project` у записи — `ValidationError`.
   - Admin: через `admin_client` создать проект и запись POST-ом → у записи ключ `XXX-1`.

**Не делаем сейчас:** WAL — шаг 7; FTS — шаг 2 по необходимости; поведение архивных проектов (скрывать в `list_projects`, запрет `add_item`) — политика сервисов, шаг 2; `AgentSession` — Phase 2.

**Проверка (агент):** `makemigrations --check`, `migrate` на тестовой БД, `uv run pytest`, `uv run ruff check`, `uv run ruff format --check`.
**Проверка (пользователь, вручную):** `migrate`, `createsuperuser`, в admin создать проект и запись — ключ `XXX-1`.

**Коммиты:** (1) SQLite IMMEDIATE/timeout; (2) модели + миграция; (3) admin; (4) тесты.

**Критика Codex учтена:** модель не изображает единую границу записи (граница — сервисы), добавлены check-констрейнты, `done_at` при `update_fields` и при создании, IMMEDIATE для SQLite сейчас, а не в шаге 7, длина префикса при коллизиях, область `position`. **Не согласен:** блокировка ради неизменяемости `key_prefix` и ретраи при `database is locked` — для одного пользователя это лишнее.

### 2. Сервисный слой + тесты
- `create_project`, `list_projects`, `add_item`, `list_items`, `search_items` (icontains по title/summary; FTS5 — позже при необходимости), `get_item`, `update_item`, `add_note`, `move_item(key, status, position)`.
- Позиции: пересчёт внутри колонки при перемещении.
- **Готово, когда:** тесты покрывают генерацию ключей и префиксов, `done_at`, перемещение, поиск.

#### Подплан шага 2

**Контекст.** Шаг 1 дал модели с инвариантами (ключи, `done_at`, констрейнты). Шаг 2 — `backlog/services.py`, единственное место бизнес-логики: MCP-тулы (шаг 3) и UI (шаг 5) только вызывают его. Сервисы синхронные (MCP обернёт в `sync_to_async` и сформирует ответ внутри той же sync-функции), принимают простые значения (slug, key, строки choices) и возвращают модели; формат ответов — дело MCP/UI.

1. **Ошибки:** `ServiceError(Exception)` → `NotFound`, `InvalidInput`, `Conflict`. Сообщения на английском, рассчитаны на Claude: что не так и что делать (`Unknown project 'blg'. Available: django-blog, agenda`). `ValidationError` из `full_clean()` → `InvalidInput` с перечнем полей; `IntegrityError` в мутациях (гонка за slug/key_prefix) → `Conflict`. `OperationalError` (SQLite lock timeout) не оборачиваем — это инфраструктурная ошибка, её ловит общий обработчик MCP/UI.
2. **Транзакции:** каждая мутация целиком (`create_project`, `add_item`, `update_item`, `move_item`, `add_note`) — в `transaction.atomic()` от первого чтения до последней записи. С `transaction_mode=IMMEDIATE` это сразу берёт write-lock, stale read/lost update исключены.
3. **Валидация входа:**
   - проект по slug, `NotFound` со списком активных slug; запись по key регистронезависимо (`blog-12` → `BLOG-12`), `NotFound`;
   - `type`, `status`, `source`, `author` — строки из choices, `priority` — `int` 1–3 или `None`, `waiting_for_me` — строго `bool`, `limit` — 1..100; ошибка перечисляет допустимые значения;
   - строки `strip()`; пустой `title`/`name`/`text`/`query` — `InvalidInput`; длины (`title`, `source_ref`, …) — через `full_clean()`.
4. **Проекты:**
   - `create_project(name, description="", slug=None, color=None)`: slug = `slugify(name)`, явный slug приводится к нижнему регистру и валидируется как slug; пустой — `InvalidInput`; занятый — `InvalidInput` (без авто-суффикса: дубль проекта скорее ошибка Claude). `color=None` — поле не передаётся, работает default модели. Префикс выводит модель.
   - `list_projects(include_archived=False)`.
5. **Порядок в колонке** — единственный источник: `(position, id)` внутри колонки статуса по всем проектам. Позиции не обязаны быть плотными (дыры после ухода карточки безвредны), но при вставке не дублируются:
   - вставка перед якорем: `position >= anchor.position` в колонке (кроме самой записи) сдвигаются `update(position=F("position") + 1)` одним запросом, запись получает `anchor.position`;
   - вставка в конец: `max(position) + 1`; в начало: сдвиг всей колонки на +1, запись получает 0;
   - соседи двигаются через `QuerySet.update()` — их `updated_at` не меняется (это не правка записи); сама запись сохраняется через `save(update_fields={"status", "position"})`, чтобы `done_at` шёл через `Item.save()`. `bulk_update` статуса не делаем.
6. **Записи:**
   - `add_item(project, title, summary, type, priority=None, source="ui", source_ref="")`: архивный проект → `InvalidInput`. Статус `backlog`, в начало колонки (свежее видно сразу).
   - `get_item(key)`: `select_related("project")`, `prefetch_related("notes")`; работает и для архивных проектов.
   - `update_item(key, *, status=UNSET, title=UNSET, summary=UNSET, priority=UNSET, waiting_for_me=UNSET)`: сентинел `UNSET` отличает «не передано» от `priority=None` (сброс). Смена статуса — в начало новой колонки; тот же статус — позиция не трогается. Ничего не передано — `InvalidInput`.
   - `move_item(key, status, before_key=None)`: якорь вместо индекса — UI шлёт ключ карточки, перед которой бросили (следующий сосед в SortableJS), `None` — в конец колонки. Якорь — видимая карточка, поэтому одинаково работает на общей доске, на доске с фильтром по проекту (порядок чужих карточек не меняется) и при скрытых архивных проектах; нет off-by-one при перемещении вниз. Якорь не в целевой колонке или неизвестен — `InvalidInput`; `before_key == key` — no-op.
7. **Чтение и поиск** — единая политика архивов: `include_archived=False` по умолчанию; явно переданный `project` (даже архивный) показывает свои записи.
   - `list_items(project=None, status=None, type=None, waiting_for_me=None, include_archived=False)`: колонки в порядке `Status` (`Case/When`), внутри `position, id`; `select_related("project")`. Возвращает ленивый QuerySet, чтобы UI мог резать Done («последние N», «ещё»); вычислять его надо внутри sync-кода.
   - `search_items(query, project=None, limit=20, include_archived=False)`: слова запроса — AND, каждое `icontains` в title, summary или key (OR по полям); все статусы, включая done (цель — дубли). Порядок `-updated_at, -id`, возвращает список. Ограничение: в SQLite `icontains` регистронезависим только для ASCII (умлауты — нет); FTS5 — позже при необходимости.
8. **Заметки:** `add_note(key, text, author="me")`: в той же транзакции обновляет `updated_at` записи (заметка = активность).
9. **Тесты** (`backlog/tests/test_services.py`):
   - проекты: slug из name, явный slug нормализуется, занятый slug, пустой name, `list_projects` скрывает архивные;
   - `add_item`: ключ `BLOG-1`, статус backlog, встаёт первым, неизвестный проект (сообщение со списком slug), архивный проект, неверные type/priority/source;
   - `get_item`/`update_item`: key регистронезависимо, `NotFound`, `priority=None` сбрасывает, непереданное не трогается, `done_at` через `update_item`, смена статуса ставит в начало колонки, пустой update, `waiting_for_me="yes"` отклоняется;
   - `move_item`: вверх/вниз в колонке, между колонками, в пустую колонку, в конец (`None`), чередующиеся карточки двух проектов (перенос внутри одного проекта не меняет порядок чужих), якорь из другой колонки, `before_key == key`, `updated_at` соседей не меняется, `done_at` при переносе в/из done;
   - `list_items`: фильтры, порядок колонок, архивные скрыты по умолчанию и видны при явном project;
   - `search_items`: несколько слов (AND), регистр, по key, done находится, пустой запрос, limit;
   - `add_note`: автор по умолчанию и `claude`, неверный author, пустой текст, `updated_at` записи растёт;
   - `create_project` при `IntegrityError` → `Conflict` (через занятый вручную префикс/мок).

**Не делаем сейчас:** FTS5; формат ответов (шаг 3); архивирование/редактирование проекта через сервисы (хватает admin); удаление записей; маппинг `OperationalError`.

**Проверка (агент):** `uv run pytest`, `uv run ruff check`, `uv run ruff format --check`, `makemigrations --check` (новых миграций нет).
**Проверка (пользователь, вручную):** `uv run manage.py shell` → `from backlog import services as s; s.create_project("Test"); s.add_item("test", "x", "why", "idea")`.

**Коммиты:** (1) ошибки, валидация, проекты; (2) записи и порядок (`add_item`, `update_item`, `move_item`); (3) чтение, поиск, заметки; тесты — вместе с каждым из них.

**Критика Codex учтена:** якорный `move_item` вместо индекса (архивные и фильтр по проекту, off-by-one вниз), транзакция на весь write-path, `status` только через `save()`, `Conflict` для `IntegrityError`, строгая валидация `author`/`priority`/`bool`/`limit`/`color`/slug, единый `include_archived`, сдвиг через `F()` вместо полной перенумерации колонки, tie-breaker в поиске. **Не согласен:** оборачивать `OperationalError` в сервисах — это не бизнес-ошибка, ей место в общем обработчике MCP/UI.

### 3. MCP-сервер
- FastMCP, 8 тулов из спеки поверх сервисов.
- Описания тулов: когда вызывать; `add_item` просит сначала вызвать `search_items`; `summary` должен быть понятен через две недели (почему, что обсуждали, решения).
- Ответы компактные (key, title, status, project); подробности — только `get_item`.
- `project` принимается по slug; ошибки — понятным текстом (например, список доступных slug).
- ASGI-диспетчер + lifespan.
- **Готово, когда:** MCP Inspector видит тулы и успешно их вызывает локально.

#### Подплан шага 3

**Контекст.** Сервисы (шаг 2) синхронные, бросают `ServiceError`. В `mcp` 2.3.0 FastMCP переименован в `MCPServer` (`from mcp.server.mcpserver import MCPServer`); `streamable_http_app(...)` возвращает Starlette-приложение, чей lifespan запускает `session_manager.run()` — он обязателен и в stateless-режиме и запускается только один раз на экземпляр. Синхронные тулы SDK гонит в anyio-поток; `ToolError` уходит модели текстом (`is_error=True`), любое другое исключение — «Error executing tool X» без деталей. Сверено по исходникам 2.3.0.

1. **Зависимость:** `mcp~=2.3.0` в `dependencies` (план опирается на внутренности 2.3); `uv lock`. Плагин anyio для pytest идёт вместе с anyio, отдельный pytest-asyncio не нужен.
2. **Модуль `backlog/mcp_server.py`** (не `mcp.py` — затенит пакет): `server = MCPServer(name="agenda", instructions=...)`. `instructions` коротко: это личный бэклог; проект — по slug из `list_projects`; перед `add_item` — `search_items`; ответы компактные, детали — `get_item`.
3. **Мост в ORM:** тулы `async`, тело — синхронная функция через `sync_to_async(..., thread_sensitive=True)`: вся работа с БД в одном потоке (SQLite — один писатель), модели превращаются в dict внутри sync-кода (никаких ленивых запросов в async). Обёртка `_call(fn, *args)` делает `close_old_connections()` до и после (как `request_started/finished` у Django) и маппит ошибки: `ServiceError` → `ToolError(str(exc))`; `OperationalError` только с «database is locked/busy» → `ToolError("Database is busy, retry in a moment.")` + лог — это и есть «общий обработчик» из шага 2; прочие `OperationalError` (нет миграций и т. п.) и всё остальное — пусть SDK скроет как crash. Один поток сериализует только MCP-вызовы, не admin, — блокировки SQLite по-прежнему возможны, их держат IMMEDIATE + timeout.
4. **Тулы (8 из спеки), типы — `Literal`, чтобы enum попал в JSON Schema и валидировался pydantic до сервиса. У каждого тула своё описание (когда вызывать, что вернёт) и описания параметров (`Annotated[..., Field(description=...)]`); `instructions` сервера их не заменяют:**
   - `list_projects()` → `[{slug, name, description, key_prefix}]`; read-only.
   - `create_project(name, description="", slug=None)` → `{slug, name, key_prefix}`. Описание: только по явной просьбе пользователя, сначала проверить `list_projects`.
   - `add_item(project, title, summary, type, priority=None, source=None, source_ref="")`: `source: Literal["chat","claude_code"] | None`; `None` → пока `claude_code`, в шагах 4/8 — по способу аутентификации (Bearer → `claude_code`, OAuth → `chat`). Описание: сначала `search_items` по ключевым словам; при похожей записи — `add_note`/`update_item` вместо дубля; `summary` — почему, что обсуждали, решения, чтобы было понятно через две недели; `source_ref` — репо/ветка/ссылка на сессию.
   - `list_items(project=None, status=None, type=None, waiting_for_me=None, limit=50)`: без `status` done исключается (иначе бэклог тонет в закрытом); `status="done"` — только done, явный `order_by("-done_at", "-id")` (у сервиса порядок колонки). Выбираем `limit + 1` строк внутри sync-кода → `{items: [...], truncated: bool}`. read-only.
   - `search_items(query, project=None, limit=20)` — все статусы; read-only.
   - `get_item(key)` → все поля + `notes: [{author, text, created_at}]`, даты ISO 8601; read-only.
   - `update_item(key, status=None, title=None, summary=None, priority=None, waiting_for_me=None)`: `None` = не менять; сброс приоритета — `priority=0`: тип `Literal[0, 1, 2, 3] | None`, адаптер переводит `0 → None` перед `services.update_item()`, `None` → `UNSET` (pydantic не отличает «не передано» от `null`). Описание: статус двигать, когда работа реально началась/закончилась; `summary` заменяется целиком — для прогресса лучше `add_note`.
   - `add_note(key, text)`: автор всегда `claude`.
   - Компактная запись везде: `{key, title, status, project}` (project = slug). Аннотации: `readOnlyHint` для чтения; `destructiveHint=False` для добавляющих `create_project`/`add_item`/`add_note`; у `update_item` не ставим (по спеке MCP по умолчанию destructive — он перезаписывает поля без истории).
   - `include_archived` в MCP не выставляем: архив — дело UI; явный `project` и так видит свои записи (политика шага 2).
5. **ASGI (`config/asgi.py`):** `get_asgi_application()` первым (setup Django), потом импорт `mcp_server`. Фабрика `build_application()` (новый `streamable_http_app` на каждый вызов — нужно тестам, т.к. `run()` одноразовый) возвращает диспетчер: `lifespan` → MCP-приложение; `http` с путём ровно `/mcp` → MCP (у SDK нет подпутей); остальное → Django. `application = build_application()`.
   - Режим: `stateless_http=True, json_response=True` — без серверных уведомлений сессии не нужны; переживает рестарт сервера без «unknown session» у клиентов; ответ обычным JSON проще для nginx.
   - **Host/Origin:** Django для `/mcp` не вызывается, значит его `ALLOWED_HOSTS` не проверяется. Передаём `TransportSecuritySettings` (защита включена явно): `allowed_hosts` = каждый хост из `ALLOWED_HOSTS` как `host` и `host:*`; `allowed_origins` = `http(s)://host` и `:*` для них + `CSRF_TRUSTED_ORIGINS`. SDK понимает только точные хосты, поэтому wildcard-записи Django (`*`, `.example.com`) → `ImproperlyConfigured` при старте, а не молчаливое отключение. Без Origin запрос пропускается (так делает SDK) — серверные клиенты его не шлют; `allowed_origins` — проверка, не CORS.
   - **Временный замок до шага 4:** без `DEBUG` диспетчер отвечает на `/mcp` 403 — неаутентифицированный пишущий эндпоинт физически не поднимется в проде. Шаг 4 заменяет замок проверкой Bearer.
6. **Тесты:**
   - `backlog/tests/test_mcp_tools.py` — через in-memory `mcp.Client(server)`, `@pytest.mark.anyio` + `django_db(transaction=True)` (`sync_to_async` работает в своём потоке и не видит транзакцию теста): список 8 тулов и read-only аннотации, `add_item` упоминает `search_items`; сквозной сценарий create_project → add_item → search → get_item → update_item (статус, `priority=0`) → add_note (`author=claude`); `list_items` без done по умолчанию, `status=done`, `truncated`; ошибки — неизвестный проект (текст со списком slug), неверный enum (ошибка схемы), `OperationalError` (мок) → понятный текст.
   - `backlog/tests/test_asgi.py` — Starlette `TestClient(build_application())` в `with` (запускает lifespan): `/admin/login/` отдаёт Django, POST `initialize` на `/mcp` → 200 JSON; Host с портом и без проходит, чужой Host → 421, чужой Origin → 403; без `DEBUG` → 403; wildcard в `ALLOWED_HOSTS` → `ImproperlyConfigured`.

**Не делаем сейчас:** аутентификацию (шаг 4 — до него `/mcp` только локально, не деплоить), `move_item` и архивирование в MCP (это UI), ресурсы/промпты MCP, FTS5.

**Проверка (агент):** `uv run pytest`, `uv run ruff check`, `uv run ruff format --check`.
**Проверка (пользователь, вручную):** `uv run uvicorn config.asgi:application`, затем `npx @modelcontextprotocol/inspector` → Streamable HTTP, `http://localhost:8000/mcp` → видны 8 тулов, `create_project`/`add_item`/`get_item` работают; `/admin/` по-прежнему открывается.

**Коммиты:** (1) зависимость `mcp`; (2) MCP-сервер с тулами + тесты тулов; (3) ASGI-диспетчер + тесты; (4) CLAUDE.md: FastMCP → MCPServer.

**Критика Codex учтена:** замок `/mcp` без `DEBUG` до шага 4, wildcard-хосты → ошибка вместо молчаливого переноса, явный `enable_dns_rebinding_protection`, пин `~=2.3.0`, маппинг только lock/busy `OperationalError`, явный порядок done и `limit + 1`, описания у всех 8 тулов, `destructiveHint` не ставится на `update_item`, ровно `/mcp`, адаптер `priority=0`. **Не согласен:** отдельные `AGENDA_MCP_ALLOWED_HOSTS` — дублирование; хосты те же, что у Django, достаточно запретить wildcard. **Отложено:** лимит заметок в `get_item` — пока истории короткие.

### 4. Bearer-токен для MCP
- Модель `ApiToken` (хеш, имя, created_at, last_used_at), management-команда `create_token`.
- Проверка заголовка `Authorization: Bearer …` в ASGI-слое перед MCP; без токена — 401.
- **Готово, когда:** `claude mcp add --transport http backlog http://localhost:8000/mcp --header "Authorization: Bearer …"` работает, Claude Code создаёт и читает записи.

#### Подплан шага 4

**Контекст.** После шага 3 `/mcp` работает без аутентификации и поэтому закрыт замком: без `DEBUG` отвечает 403. Шаг 4 заменяет замок Bearer-токенами, чтобы Claude Code подключался через `claude mcp add --header "Authorization: Bearer …"`. По CLAUDE.md `/mcp` никогда не бывает без аутентификации, в том числе в `DEBUG`.

**Механизм — встроенный в SDK, а не своя проверка в диспетчере.** `MCPServer(token_verifier=..., auth=AuthSettings(...))` в 2.3.0 сам вешает на `/mcp` `AuthenticationMiddleware` (`BearerAuthBackend`, схема `bearer` без учёта регистра) и `RequireAuthMiddleware`: без токена или с неверным — 401 с `WWW-Authenticate: Bearer error="invalid_token"`, для любого HTTP-метода. На шаге 8 OAuth встанет в тот же verifier (плюс `resource_server_url` для protected-resource metadata). Своя проверка в диспетчере дублировала бы это, и на шаге 8 её пришлось бы переписать.

Сверено по исходникам 2.3.0:
- `auth` без verifier — ошибка; verifier без `auth` — middleware не ставится, всё получает 401.
- С `resource_server_url=None` и без `auth_server_provider` SDK не добавляет роутов и не выдаёт предупреждений; `issuer_url` обязателен в `AuthSettings`, но не используется.
- Lifespan middleware пропускает.
- Auth стоит до Host/Origin-проверки: чужой Host без токена → 401, с токеном → 421.

1. **Модель `ApiToken`** (`backlog/models.py`, миграция):
   - `name` (уникальное, до 100 символов: «laptop», «work-pc»); `token_hash` (SHA-256 hex, уникальный, `editable=False`); `created_at`; `last_used_at` (null).
   - SHA-256 без соли и без HMAC достаточно: токен — 256 бит случайности (`secrets.token_urlsafe(32)`), перебор бессмыслен. Медленный хеш тормозил бы каждый запрос, а HMAC с `SECRET_KEY` инвалидировал бы все токены при ротации ключа. Поиск — по индексу хеша; тайминг-атака на сравнение хешей неприменима.
   - Формат токена: `agd_` + `token_urlsafe(32)`. По префиксу утёкший токен находят grep и секрет-сканеры.
2. **Сервисы** (`backlog/services.py`):
   - `create_api_token(name) -> (ApiToken, raw_token)` через `@_mutation`: `strip`, пустое имя и длина — `InvalidInput` (через `full_clean`), занятое — `InvalidInput`; гонка за имя → `IntegrityError` → `Conflict` (уже делает `_mutation`). Сырой токен возвращается один раз и нигде не хранится.
   - `authenticate_token(raw) -> ApiToken | None`: пустая строка или не `str` → `None` сразу; иначе хеш и поиск. При успехе `last_used_at` обновляется одним атомарным запросом, не чаще раза в 5 минут: `filter(pk=..., Q(last_used_at__isnull=True) | Q(last_used_at__lt=now - 5 мин)).update(last_used_at=now)`. `OperationalError` при этой записи ловим и логируем: сбой телеметрии не должен давать 401.
   - Отзыв токена — удаление в admin; отдельный сервис не нужен.
3. **Verifier** (`backlog/mcp_server.py`):
   - `ApiTokenVerifier.verify_token(token)` через `sync_to_async(thread_sensitive=True)` → `AccessToken(token=..., client_id=f"api-token:{name}", scopes=[])` или `None`.
   - Из `_run_sync` выносим общую обёртку с `close_old_connections()` до и после; маппинг `ServiceError → ToolError` остаётся только у тулов.
   - `OperationalError` при поиске токена (база заблокирована) не глотаем → 500. Честнее ложного 401, после которого клиент выбросил бы рабочие учётные данные.
   - Сырой токен не логируем и не кладём в `client_id`.
   - `MCPServer(..., token_verifier=ApiTokenVerifier(), auth=AuthSettings(issuer_url=..., resource_server_url=None))`. В `issuer_url` пока плейсхолдер `http://localhost`: SDK его не использует, настоящий адрес (`AGENDA_PUBLIC_URL`) появится на шаге 8 вместе с OAuth.
   - `source` по умолчанию остаётся `claude_code`: через Bearer ходит только Claude Code. Различать по способу входа (`get_access_token()`) начнём на шаге 8.
4. **Диспетчер** (`config/asgi.py`): убрать замок по `DEBUG`. Host/Origin-проверка и маршрут `/mcp` остаются как есть.
5. **Management-команда** `uv run manage.py create_token <name>`:
   - печатает токен один раз и пример `claude mcp add --transport http agenda <URL>/mcp --header "Authorization: Bearer <token>"`;
   - в `help` предупреждение: токен показывается один раз, а переданный в команду попадёт в историю шелла;
   - ошибка сервиса → `CommandError`.
6. **Admin:**
   - список: name, created_at, last_used_at;
   - `token_hash` не показывается нигде, в том числе на странице просмотра;
   - добавление и изменение запрещены: сырой токен в admin негде показать один раз, для этого есть команда; переименовать — удалить и создать заново;
   - удаление, включая массовое, — это отзыв токена.
7. **Тесты** (ASGI-тесты уже `django_db(transaction=True)`: verifier ходит в БД из другого потока):
   - `test_tokens.py`:
     - формат и уникальность токена, в БД только хеш;
     - `authenticate_token`: верный, неверный, пустой, удалённый;
     - троттлинг `last_used_at` (патч `timezone.now`), `OperationalError` при обновлении не ломает вход;
     - пустое, слишком длинное и занятое имя;
     - команда `create_token`: вывод содержит токен, занятое имя → `CommandError`;
     - admin: добавить нельзя, хеш не отображается на странице просмотра.
   - `test_asgi.py`:
     - без заголовка → 401 и `WWW-Authenticate`; неверный токен, `Bearer ` без токена, `Basic …` → 401; GET без токена → 401;
     - верный токен → 200 без `DEBUG` (заменяет тест замка); `bearer` в нижнем регистре → 200; удалённый токен → 401;
     - Host/Origin-тесты — с валидным токеном, плюс чужой Host без токена → 401 (фиксирует порядок проверок);
     - `/admin/login/` по-прежнему отдаёт Django.
   - Тесты тулов через in-memory `Client` не меняются: auth работает только на HTTP-уровне.

**Не делаем сейчас:** OAuth, protected-resource metadata и `AGENDA_PUBLIC_URL` (шаг 8); scopes; срок жизни токенов; rate limiting на неверные токены (при 256 битах бессмысленен, при необходимости — в nginx); `source` по способу входа (шаг 8); видимый префикс токена (в admin токен узнают по имени).

**Проверка (агент):** `uv run pytest`, `uv run ruff check`, `uv run ruff format --check`, `makemigrations --check`.

**Проверка (пользователь, вручную; `AGENDA_ENV_FILE` указывает на ваш env-файл — заменено 2026-12-01: `.env` в корне):**
1. `uv run manage.py migrate`, затем `uv run manage.py create_token laptop` — сохранить напечатанный токен.
2. `uv run uvicorn config.asgi:application` — `AGENDA_DEBUG=True` для `/mcp` больше не нужен.
3. Inspector без заголовка → 401; с заголовком `Authorization: Bearer <token>` — тулы работают.
4. Сами, токен секретный: `claude mcp add --transport http agenda http://localhost:8000/mcp --header "Authorization: Bearer <token>"`. В новой сессии Claude Code попросить создать проект и запись и прочитать их.

**Коммиты:**
1. Подплан в `PLAN.md`.
2. Модель `ApiToken`, миграция, admin, тесты admin.
3. Сервисы токенов, команда `create_token`, тесты.
4. Verifier в MCP, замок убран, тесты ASGI.
5. CLAUDE.md: команды и раздел про auth.

**Критика (агент на Sonnet вместо Codex, у которого кончился лимит) учтена:** атомарный троттлинг `last_used_at`, который не ломает вход; без `PUBLIC_URL` до шага 8 (плейсхолдер issuer); без поля префикса; общая обёртка соединений вместо копии `_run_sync`; `OperationalError` при поиске токена → 500, а не ложный 401; хеш скрыт и на странице просмотра admin; тесты порядка auth/Host, пустого `Bearer `, `bearer` в нижнем регистре и GET без токена. **Не нужно:** `transactional_db` для ASGI-тестов — уже стоит.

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

#### Подплан шага 5

**Контекст.** Данные, сервисы и MCP готовы, но смотреть и двигать записи можно только в admin. Шаг 5 даёт Kanban-доску из раздела «Web-UI» спеки: Django-шаблоны + HTMX + SortableJS, без SPA. Вся логика остаётся в `backlog/services.py`, view — тонкие обёртки, как MCP-тулы.

**Решения.**
- **Ассеты вендорим** в `static/vendor/` (htmx 2.0.x, SortableJS 1.15.x, точные версии, минифицированные файлы с лицензией в шапке) — без CDN: нет внешней зависимости и утечки посещений. Свой CSS `static/css/app.css` без фреймворка (светлая/тёмная тема через `prefers-color-scheme` — пара CSS-переменных), свой JS `static/js/board.js`.
- **Статика под uvicorn:** `runserver` её раздаёт, uvicorn — нет. В `config/asgi.py` Django-приложение при `DEBUG` оборачивается в `ASGIStaticFilesHandler` (есть в Django, новых зависимостей нет). В проде статику отдаёт nginx после `collectstatic` (шаг 7).
- **Язык UI — английский**, как label'ы choices в моделях. i18n не включаем.
- **HTMX только там, где без него никак:** drag & drop и «Show more» в Done. Детальная страница, правка, заметки и быстрое создание — обычные формы с POST → redirect (PRG): меньше кода, работает без JS, проще тестировать.
- **Порядок в Done — по `position`**, как в остальных колонках (иначе drag внутри Done бессмыслен). `update_item` кладёт закрытую запись наверх, drag кладёт туда, куда бросили, — сверху недавние. Показываем первые `DONE_LIMIT = 20`, «Show N more» подгружает остальные одним запросом.

**1. Логин** (`config/urls.py`, `config/settings.py`, `templates/registration/login.html`):
- `LoginView`/`LogoutView` на `/login/` и `/logout/` (logout — POST-форма в шапке); `LOGIN_URL`, `LOGIN_REDIRECT_URL = "board"`, `LOGOUT_REDIRECT_URL = "login"`. `LoginView` сам отсекает чужой `next`.
- Все view — под `login_required`. Свой декоратор для HTMX-запросов без сессии: `401` + `HX-Redirect` на логин, `next` — путь страницы из `HX-Current-URL` (не URL самого `move`), собранный через `redirect_to_login`. Иначе htmx вставил бы страницу логина внутрь колонки. htmx 2 обрабатывает `HX-Redirect` до проверки статуса — проверить в браузере.

**2. Сервисы** (`backlog/services.py`) — только то, чего не хватает UI:
- `board(project=None, waiting_for_me=None, done_limit=DONE_LIMIT)` → колонки `{status, label, items, count, more}` в порядке `Status`; `count` — полный, `items` у Done обрезаны, `more` — число скрытых. Построен на `list_items` (те же фильтры, архивные скрыты) плюс один `values("status").annotate(Count)`.
- `done_rest(project, waiting_for_me, offset)` — оставшиеся карточки Done для «Show more».
- `sidebar()` → активные проекты с числом открытых (не done) записей и число `waiting_for_me` не в done.

**3. URL и view** (`backlog/views.py`, `backlog/urls.py`):

| URL | Метод | Что делает |
|---|---|---|
| `/` | GET | доска; `?project=<slug>`, `?waiting=1` |
| `/board/done/` | GET (HTMX) | остаток Done, те же фильтры |
| `/items/new/` | GET, POST | форма создания (страница; `?project=` предвыбирает) → `add_item(source="ui")` → redirect на доску |
| `/items/<key>/` | GET, POST | детальная страница; POST — правка через `update_item` → redirect |
| `/items/<key>/notes/` | POST | `add_note(author="me")` → redirect на детальную |
| `/items/<key>/move/` | POST (HTMX) | `move_item(key, status, before_key)` |

- `django.forms.Form` только для парсинга/типов (priority `""`/`1..3` → `int|None`, мусор → ошибка формы; checkbox → bool); суть валидирует сервис. `ServiceError` при POST формы → форма с ошибкой, статус 400. `NotFound` → 404. Неизвестный `?project=` → 404; архивный проект по прямой ссылке показывается, в сайдбаре его нет.
- CSRF: токен в `<meta>`, `board.js` добавляет `X-CSRFToken` в `htmx:configRequest` — так он попадает и в `htmx.ajax`. Обычные формы — `{% csrf_token %}`.

**4. Шаблоны** (`templates/`): `base.html` (шапка: название, «+», logout; сайдбар; контент), `backlog/board.html`, партиалы `_column.html`, `_card.html`, `_counts.html` (OOB-счётчики колонок и сайдбара), `backlog/item_detail.html`, `backlog/item_new.html`.
- **Карточка:** `<div class="card">` с полосой цвета проекта (`style="--project: {{ color }}"`; цвет валидирован регэкспом и `max_length=7`, плюс автоэкранирование), key, title-ссылка, растянутая на всю карточку через `::after`, иконка типа (маленький inline-SVG-спрайт с `aria-label`), источник (`Chat` / `Claude Code`; `ui` не показываем), бейдж «waiting», маркер приоритета.
- **Сайдбар:** «Waiting for you (N)» → `?waiting=1`; «All projects»; проекты с цветной точкой и счётчиком открытых; активный фильтр подсвечен. Уже 768px — сайдбар над доской в `<details>`.
- **Колонки:** заголовок со счётчиком; «+» в шапке и у Backlog ведёт на `/items/new/?project=…&next=…`. Колонки на телефоне — горизонтальный скролл со `scroll-snap`.
- **Детальная страница:** key, проект, тип, источник и `source_ref`, даты; форма правки (title, summary, status, priority, waiting_for_me) сразу на странице; summary в режиме просмотра — `linebreaksbr`; заметки с автором и временем, форма новой заметки внизу; ссылка «← Board».
- **Создание:** select активных проектов, title, type (по умолчанию `idea`), priority, summary. Успех → redirect на `next` (проверенный `url_has_allowed_host_and_scheme`) или на доску. Нет проектов — подсказка создать проект в admin или через MCP.

**5. Drag & drop** (`static/js/board.js`):
- SortableJS на каждом списке карточек, общая `group`, `draggable: ".card"`, `delay` + `delayOnTouchOnly: true`, чтобы на телефоне горизонтальный скролл не начинал перетаскивание. Ссылка в карточке — `draggable="false"`.
- `onEnd`: `evt.from === evt.to && oldIndex === newIndex` → ничего. Иначе якорь `before` — ближайший следующий `.card` в целевом списке; если его нет, а у колонки есть скрытый остаток («Show more» несёт `data-next-key` — key первой скрытой карточки), — этот key; иначе пусто (в конец). Так карточка, брошенная в низ свёрнутой Done, остаётся видимой там, куда её бросили.
- `htmx.ajax("POST", url, {values, swap: "none"})`. Ответ 200 — `_counts.html` с `hx-swap-oob` (счётчики колонок и сайдбара). Не-2xx (htmx 2 их не свапает) — в `htmx:responseError` показываем сообщение и перезагружаем страницу: DOM возвращается к состоянию сервера.
- «Show more»: `hx-get="/board/done/?…"`, `hx-target` — сама кнопка, `hx-swap="outerHTML"`; ответ — оставшиеся карточки, Sortable уже висит на списке.

**6. Тесты** (`backlog/tests/test_views.py`; `board`/`sidebar`/`done_rest` — в `test_services.py`):
- без логина: страницы → 302 на `/login/`; HTMX-запрос → 401 + `HX-Redirect` с `next` из `HX-Current-URL`; логин с `next=//evil.com` → на доску; logout по POST;
- CSRF: `Client(enforce_csrf_checks=True)` — `move` без токена → 403, с заголовком `X-CSRFToken` → 200;
- статика: ASGI-приложение при `DEBUG` отдаёт `static/vendor/htmx…`;
- доска: 5 колонок, счётчики, фильтр по проекту и `waiting=1`, неизвестный проект → 404, архивные скрыты на общей доске, Done обрезана, `data-next-key` верный, `/board/done/` отдаёт остаток;
- `move`: статус и позиция через якорь, пустой `before` → в конец, якорь в другой колонке (сдвинут параллельно) → 400, неверный статус → 400, неизвестный key → 404, GET → 405, ответ содержит OOB-счётчики; move с якорем на доске `waiting=1`;
- детальная: summary и заметки видны; правка меняет поля, пустой title и priority `"abc"`/`"5"` → 400 с ошибкой; заметка с `author=me`;
- создание: `source=ui`, статус backlog, архивный проект → 400, `next` на чужой хост игнорируется;
- `board`/`sidebar`: счётчики не зависят от `done_limit`, архивные проекты не попадают.

**Не делаем сейчас:** правку типа и проекта записи, создание/архивирование проектов из UI (admin/MCP), удаление записей, markdown в summary, поиск в UI, live-обновление доски при изменениях через MCP, i18n.

**Проверка (агент):** `uv run pytest`, `uv run ruff check`, `uv run ruff format --check`, `makemigrations --check`; запуск `uvicorn` и прогон в браузере (desktop и 375px), если браузер доступен.

**Проверка (пользователь, вручную):**
1. `uv run manage.py createsuperuser` (если ещё нет), `uv run uvicorn config.asgi:application`, открыть `http://localhost:8000/` → редирект на логин.
2. Создать запись через «+», перетащить между колонками и внутри колонки, обновить страницу — порядок сохранился.
3. Открыть карточку, поправить, добавить заметку; отметить waiting — появилась в сайдбаре.
4. DevTools → ширина телефона: колонки скроллятся горизонтально, drag работает пальцем (эмуляция touch).

**Коммиты:**
1. Подплан в `PLAN.md`.
2. Вендорные htmx/SortableJS, статика под ASGI, базовый шаблон, CSS, логин/логаут.
3. Сервисы `board`/`done_rest`/`sidebar` + тесты.
4. Доска, сайдбар, фильтры, Done «Show more» + тесты.
5. Drag & drop: `move`, `board.js`, HTMX-декоратор логина + тесты.
6. Детальная страница, правка, заметки + тесты.
7. Создание записи + тесты.
8. CLAUDE.md: UI-маршруты и где лежат ассеты.

**Критика (агент на Sonnet вместо Codex, у которого кончился лимит) учтена:** htmx 2 не свапает 4xx — откат через перезагрузку в `htmx:responseError`; `swap: "none"` для `htmx.ajax`; статика под uvicorn через `ASGIStaticFilesHandler`; якорь — только `.card`, сравнение `evt.from === evt.to`; `delayOnTouchOnly`, `draggable="false"` на ссылке; CSRF через `htmx:configRequest`; `next` из `HX-Current-URL`; брошенная в низ свёрнутой Done карточка не прячется (`data-next-key`); правка/заметки/создание — обычные формы с PRG вместо HTMX. **Не согласен:** цвет с `\n` — не пройдёт `max_length=7`; `?done=all` с `hx-select` вместо `/board/done/` рендерил бы всю доску ради одной колонки; объединять агрегаты сайдбара в один запрос — экономия без пользы.

#### Дополнение к шагу 5: создание проектов и переключатель темы

**Контекст.** После ручной проверки UI (заметка в TEST-2) не хватает двух вещей: проект можно создать только в admin или через MCP, а тема всегда следует системной настройке. Обе правки маленькие и не меняют модель.

**1. Создание проекта из UI.**
- `/projects/new/` (GET, POST), под `login_required` из `backlog/views.py`; обычная форма с PRG, как у создания записи.
- `ProjectCreateForm` (`backlog/forms.py`): name, slug (необязательный, подсказка «leave empty to derive from the name»), description (textarea), color (`<input type="color">`, по умолчанию `#6b7280`; браузер всегда шлёт `#rrggbb`).
- View вызывает существующий `services.create_project(name, description, slug=slug or None, color=color)` (Django `CharField` уже обрезает пробелы, так что `"  "` → `None`). `ServiceError` → ошибка формы, 400; гонка по slug/префиксу уже превращается в `Conflict` через `_mutation`. Успех → redirect на доску проекта, slug через `urlencode`.
- Slug в форме нужен: из кириллического названия `slugify` даёт пустую строку, и сервис отвечает «pass a slug explicitly» — сообщение покажется в форме. Slug из одних цифр получает префикс `P` (fallback в `derive_key_prefix`).
- `create_project`: если занятый slug принадлежит архивному проекту, сообщение говорит об этом («…already exists (archived)»), иначе в UI непонятно, где он.
- Ссылки: «+» рядом с заголовком «Projects» в сайдбаре; подсказки «No projects yet» в сайдбаре и на `/items/new/` ведут на `/projects/new/` вместо admin.
- Тесты (`test_views.py`; сообщение — в `test_services.py`): без логина → 302; GET → 200; создание с выведенным slug и цветом → redirect на доску проекта; кириллическое имя без slug → 400 с сообщением, со slug → создан; slug в верхнем регистре нормализуется; кириллический slug, пустое и слишком длинное имя, плохой цвет, занятый slug (в т.ч. архивного проекта) → 400; «+» в сайдбаре и ссылка из пустого `/items/new/`.

**2. Переключатель темы.**
- Режимы Auto / Light / Dark. Auto — как сейчас, по `prefers-color-scheme`. Выбор хранится в `localStorage` (ключ `theme`, значения `light`/`dark`; Auto — ключ удалён) — настройка конкретного браузера, сервер о ней не знает.
- CSS (`static/css/app.css`): тёмные токены — для `:root[data-theme="dark"]` и внутри `@media (prefers-color-scheme: dark)` для `:root:not([data-theme="light"])`, два блока рядом и с одинаковым содержимым; явные `color-scheme: light`/`dark` для принудительных тем, иначе поля форм и скроллбары останутся системными.
- `base.html`: короткий inline-скрипт в `<head>` до CSS ставит `data-theme` из `localStorage` — только `light`/`dark`, остальное игнорирует, всё в `try/catch` (в приватном режиме хранилище может бросать) — без мигания светлой темой.
- Кнопка: настоящая `<button type="button">` в шапке (и на странице логина) с видимым текстом «Theme: Auto/Light/Dark»; по клику Auto → Light → Dark. Подпись ставит `static/js/theme.js` при загрузке (в HTML — нейтральное «Theme»). Отдельный `aria-live` не нужен: скринридер читает новый текст кнопки, которая остаётся в фокусе.
- Тесты: один assert, что `base.html` подключает скрипт темы и кнопку; поведение — проверка в браузере.

**Не делаем:** хранение темы на сервере, архивирование/редактирование проектов из UI (admin), палитра цветов, `light-dark()` вместо двух блоков токенов.

**Проверка (агент):** `uv run pytest`, `ruff check`, `ruff format --check`, `makemigrations --check`; в headless Chromium: создание проекта (латиница; кириллица со slug), переключение темы с перезагрузкой (сохраняется, без мигания), Auto при тёмной системе (`emulate_media`), ширина 375px.

**Проверка (пользователь):** создать проект через «+» в сайдбаре; переключить тему, перезагрузить страницу.

**Коммиты:**
1. Подплан в `PLAN.md`.
2. Создание проекта из UI + тесты.
3. Переключатель темы + строка в CLAUDE.md.

**Критика (агент на Sonnet вместо Codex, у которого лимит) учтена:** явный `color-scheme` для принудительных тем; Auto удаляет ключ, неверные значения игнорируются; подпись кнопки только из JS; кнопка `type="button"` с видимым текстом; сообщение про занятый архивным проектом slug; больше тестов формы; CLAUDE.md в коммите темы. **Не нужно:** обработка гонки — `_mutation` уже даёт `Conflict`; префикс для цифрового slug — уже fallback `P`; `light-dark()` — два блока проще и работают в старых браузерах.

### 6. Тесты
- Модели, сервисы, MCP-тулы (in-memory клиент), auth MCP (401 без токена), основные view (логин обязателен, move).
- **Готово, когда:** `uv run pytest` и `uv run ruff check` зелёные.

#### Подплан шага 6

**Контекст.** Всё, что перечислено в шаге 6, уже написано по ходу шагов 1–5: 216 тестов, `pytest` и `ruff` зелёные, покрытие `backlog` + `config` — 99% (замер `uv run --with pytest-cov`, в зависимости не добавляем). Модели, сервисы, MCP-тулы через in-memory `Client`, 401 без токена (`test_asgi.py`), view с логином и move — есть. Шаг сводится к закрытию реальных пробелов, в первую очередь продовых веток `config/settings.py` перед деплоем (шаг 7).

**1. Правка в `config/settings.py`.** Пустой `AGENDA_DATABASE_URL` при `DEBUG=False` сейчас даёт `DATABASES = {"default": {}}` (django-environ только warning'ует) — приложение стартует и падает на первом запросе к БД. Считать пустое значение отсутствующим: читать `env.str("DATABASE_URL", default="").strip()` один раз; без него в проде — `ImproperlyConfigured("Set AGENDA_DATABASE_URL …")`, как для `SECRET_KEY`.

**2. Тесты настроек (`backlog/tests/test_settings.py`).**
- Helper `load_settings(**env)`: подменяет окружение через `mock.patch.dict(os.environ, …, clear=True)` — все `AGENDA_` из теста, ничего из оболочки; `None` удаляет переменную; `read_env` пишет в `os.environ`, и это тоже откатывается — и исполняет `config/settings.py` как **свежий модуль** (`importlib.util.spec_from_file_location` + `exec_module`, без регистрации в `sys.modules`). `importlib.reload` не годится: он не удаляет атрибуты, которые новый прогон не задал (`SECURE_PROXY_SSL_HEADER` остался бы), и после исключения оставляет модуль полуинициализированным. Существующий reload-тест переводится на helper. `django.conf.settings` собран из `config.test_settings` и не затрагивается.
- `AGENDA_ENV_FILE` на несуществующий файл и на каталог → `ImproperlyConfigured` с путём.
- `AGENDA_ENV_FILE` на файл во `tmp_path` → читается переменная, которой нет в окружении (`AGENDA_TIME_ZONE` → `TIME_ZONE`); уже заданная в окружении переменная побеждает файл.
- `AGENDA_SECRET_KEY` пустой и из пробелов → `ImproperlyConfigured`.
- `DEBUG=False` без `DATABASE_URL` и с пустым → `ImproperlyConfigured`; `DEBUG=True` без него → `BASE_DIR / "db.sqlite3"` с `IMMEDIATE`/20.
- `AGENDA_USE_X_FORWARDED_PROTO=True` → `SECURE_PROXY_SSL_HEADER`; по умолчанию атрибута нет.

**3. Мелкие ветки.**
- `test_admin.py`: у существующей записи `project` нет среди полей формы (`response.context["adminform"].form.fields`), на странице добавления — есть.
- `test_views.py`: непустая заметка к несуществующему ключу (в т.ч. в нижнем регистре) → 404.

**Не делаем:** тесты ради 100% (`__repr__`/`__str__`, защитные ветки `_text`/`_mutation`), pytest-cov в зависимостях, браузерные e2e-тесты.

**Проверка:** `uv run pytest`, `ruff check`, `ruff format --check`; `test_settings.py` отдельно, первым и последним в прогоне; повторный замер покрытия — `config/settings.py` ≈100%.

**Коммиты:**
1. Подплан в `PLAN.md`.
2. Пустой `DATABASE_URL` в проде — ошибка конфигурации + тесты настроек.
3. Тесты admin и 404 заметки.

**Критика (агент на Sonnet вместо Codex, у которого лимит) учтена:** свежий модуль вместо `reload`; `read_env` не перезаписывает заданные переменные и пишет в `os.environ` мимо monkeypatch; ключи в env-файле с префиксом `AGENDA_`; пустой `DATABASE_URL`; пробельный `SECRET_KEY`; каталог вместо файла; проверка admin по полям формы; 404 — с непустым текстом, чтобы не попасть в ветку невалидной формы.

### 7. Установка: локально или на сервере (Docker вместо systemd, решение 2026-12-02)
- Пользователь выбирает режим: локально (`127.0.0.1`, systemd user-юнит; UI и Claude Code) или на сервере (nginx + HTTPS; нужен для чат-коннектора и шага 8).
- **Готово, когда:** локально UI и Claude Code работают через user-юнит по `deploy/README.md`; требования к серверу описаны там же.
- **Выкат на реальный сервер — был отложен** (решение 2026-11-30; возобновлён 2026-12-02, см. подплан Docker ниже). Исходный план выката:
  - systemd-юнит с uvicorn на unix-сокете или localhost-порту; env-файл вне репозитория.
  - nginx: proxy на приложение, для `/mcp` — `proxy_buffering off`, увеличенные таймауты; static через nginx (`collectstatic`).
  - HTTPS (certbot или существующий сертификат), `DEBUG=False`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, secure cookies.
  - SQLite в WAL-режиме, ежедневный бэкап.
  - Почта сейчас захардкожена в консоль (`MAILERS`); если понадобится отправка (сброс пароля, письма об ошибках) — вынести backend в env.
  - Скрипт/инструкция обновления (pull, `uv sync`, migrate, collectstatic, restart).
  - **Готово, когда:** UI доступен по HTTPS с логином, Claude Code работает с публичным `/mcp` по токену.

#### Подплан шага 7

**Контекст.** Деплой на конкретный сервер откладываем. Вместо этого приложение поддерживает два режима, пользователь выбирает сам:
- **Локально** — на своей машине, `http://127.0.0.1:8765`: UI и Claude Code на этой же машине.
- **На сервере** — за nginx с HTTPS, доступ отовсюду.

Коннектор claude.ai (чат, iOS) ходит к MCP из облака Anthropic и `localhost` не видит, поэтому чат-коннектор и OAuth (шаг 8) — только серверный режим; туннели вне плана. Мешают локальному режиму сейчас две вещи: статику отдаёт только `DEBUG` (`config/asgi.py`), а режим WAL для SQLite из старого шага 7 не сделан (нужен в обоих режимах).

**1. Код.**
- `AGENDA_SERVE_STATIC` (bool, по умолчанию `= DEBUG`) в `config/settings.py`; `build_application()` в `config/asgi.py` смотрит на `settings.SERVE_STATIC` вместо `DEBUG`. `ASGIStaticFilesHandler` отдаёт файлы через finders с `insecure=True`, без `collectstatic` и без DEBUG (проверено по исходникам) — годится для локального режима, на сервере статику отдаёт nginx.
- WAL: `"init_command": "PRAGMA journal_mode=WAL;"` (`synchronous` остаётся `FULL`: при `NORMAL` сбой питания может потерять последние записи и выдать тот же ключ повторно) в SQLite `OPTIONS` рядом с `IMMEDIATE`/`timeout` (Django ≥5.1 выполняет его на каждом соединении); OPTIONS из `DATABASE_URL` по-прежнему важнее.
- Тесты: `test_asgi.py` — существующий тест статики переводится на `SERVE_STATIC` + случай «без DEBUG, но с флагом»; `test_settings.py` (helper `load_settings`) — флаг следует за DEBUG по умолчанию, `init_command` есть и перекрывается URL. Сам режим WAL на `:memory:` не проверить — только вручную на файле.

**2. `.env.example`** — общая часть и две секции режимов. Строки режимов закомментированы, включается ровно одна (при повторе ключа `read_env` берёт первое значение, systemd — последнее); `DATABASE_URL` с плейсхолдером тоже закомментирован, чтобы забытая правка падала сразу с понятной ошибкой:
- *Local:* `DEBUG=False`, `SERVE_STATIC=True`, `ALLOWED_HOSTS=localhost,127.0.0.1`, `DATABASE_URL=sqlite:////home/<user>/.local/share/agenda/db.sqlite3` (абсолютный путь: ни `~`, ни `%h` в env-файле не раскрываются), secure-флаги не включать — браузер не примет secure-cookie по http, и логин молча не пройдёт.
- *Server:* домен в `ALLOWED_HOSTS` (без wildcard — `/mcp` их отвергает) и `CSRF_TRUSTED_ORIGINS=https://…`, `STATIC_ROOT`, `USE_X_FORWARDED_PROTO`, secure cookies, SSL redirect, HSTS.
- Генерация `SECRET_KEY` одной строкой, как раньше; создавать файл с `umask 077`.

**3. `deploy/`.**
- `deploy/agenda-local.service` — *(переменная окружения убрана 2026-12-01: `.env` в корне)* systemd user-юнит: `WorkingDirectory=<путь к репозиторию>` (плейсхолдер), `Environment=AGENDA_ENV_FILE=%h/.config/agenda/.env`, `ExecStart=<repo>/.venv/bin/uvicorn config.asgi:application --host 127.0.0.1 --port 8765` (не `uv run`: у user-юнита минимальный PATH, а `uv run` при старте может полезть синхронизировать), `Restart=on-failure`, `WantedBy=default.target`.
- `deploy/README.md`:
  - **Выбор режима:** таблица, что где работает.
  - **Локальная установка:** `uv sync --frozen`, env-файл, `migrate`, `createsuperuser`, `create_token`, юнит в `~/.config/systemd/user/`, `systemctl --user enable --now`, `loginctl enable-linger` (иначе юнит стартует только при входе в систему), `claude mcp add --transport http --scope user agenda http://127.0.0.1:8765/mcp --header "Authorization: Bearer …"`.
  - **Обновление:** `git pull && uv sync --frozen && migrate && systemctl --user restart`.
  - **Бэкап:** онлайн-бэкап через модуль `sqlite3` Python (CLI может не стоять), источник read-only, чтобы опечатка в пути не дала пустой бэкап; при WAL `cp` небезопасен.
  - **Сервер:** короткий раздел ключевых требований без шаблонов. Что в нём:
    - отдельный пользователь, uvicorn на unix-сокете (`--uds`, `RuntimeDirectory`, доступ группы nginx);
    - для `/mcp` — `proxy_buffering off` и длинные таймауты;
    - `X-Forwarded-Proto`;
    - `collectstatic` + `location /static/`;
    - `check --deploy`.
  - Полные шаблоны (системный юнит, nginx, update/backup-таймер) — когда дойдём до реального сервера.
- Строка в CLAUDE.md про два режима и `deploy/README.md`; в `PLAN.md` шаг 7 переименовать в «Установка: локально или на сервере» с этим подпланом, выкат на реальный сервер — отдельным пунктом шага 7 на потом; шаг 8 пометить «только сервер».

**Не делаем:** Docker, launchd/Windows (одна строка «запусти uvicorn вручную»), туннели, скрипт-мастер установки, шаблоны для сервера и выкат.

**Проверка:** `uv run pytest`, `ruff check`, `ruff format --check`. Ручная проверка в изолированном окружении:
- env-файл и каталог данных — в scratchpad; uvicorn поднимаю на свободном порту с этим env, `DEBUG=False`;
- UI: логин и CSS (статика без DEBUG);
- `/mcp` с токеном: `list_projects`;
- в файловой БД `PRAGMA journal_mode` = `wal`;
- `systemd-analyze --user verify` для юнита.

Реально установить юнит в свою систему — твой шаг по README.

**Коммиты:**
1. Подплан в `PLAN.md`.
2. `SERVE_STATIC` + тесты.
3. WAL + тесты.
4. `.env.example` с секциями Local/Server.
5. `deploy/` + README + строка в CLAUDE.md.

**Критика (агент на Sonnet вместо Codex, у которого лимит) учтена:** `init_command` и `ASGIStaticFilesHandler` без DEBUG проверены по исходникам; абсолютный путь к БД в env-файле; `mkdir` каталога данных; `.venv/bin/uvicorn` вместо `uv run` и `WorkingDirectory`; `enable-linger`; секция обновления; бэкап через `.backup`; secure-флаги локально выключены; серверные шаблоны урезаны до раздела в README — без сервера их не проверить.

#### Дополнение к шагу 7: `.env` в корне репозитория

**Контекст.** Сейчас env-файл читается, только если задан `AGENDA_ENV_FILE`, и по документации лежит в `~/.config/agenda/`. Цель была, чтобы агенты не могли его прочитать. На практике это лишний шаг перед каждой командой `manage.py`. Решение пользователя от 2026-12-01: как принято, `.env` лежит в корне репозитория и подхватывается сам. От чтения агентами по-прежнему защищают глобальное правило «Secrets», hook `bash-secrets-guard` и `.gitignore` (`.env*`, `!.env.example`).

**1. `config/settings.py`.** Поиск env-файла:
- `AGENDA_ENV_FILE` не задан → читается `BASE_DIR / ".env"`, если файл есть; если нет — только переменные окружения (сервер с systemd `EnvironmentFile` или без файла).
- `AGENDA_ENV_FILE=<путь>` → этот файл, он обязан существовать, как сейчас. Пригодится на сервере или для второго конфига.
- `AGENDA_ENV_FILE=""` → файл не читается вовсе. Это нужно тестам.

Переменные окружения по-прежнему важнее файла.

**2. Изоляция тестов.**
- `config/test_settings.py` ставит `AGENDA_ENV_FILE=""` после очистки `AGENDA_`, иначе тесты подхватят настоящий `.env` из корня, например `DEBUG=True`.
- В `backlog/tests/test_settings.py` `BASE_ENV` получает `AGENDA_ENV_FILE: ""`.
- Новый тест на поведение по умолчанию копирует `config/settings.py` во `tmp_path/config/` и кладёт рядом `tmp_path/.env`. `BASE_DIR` считается от `__file__`, так что настоящий `.env` тест не читает. Проверяются два случая: значения из `.env` подхватываются; без `.env` и без `AGENDA_ENV_FILE` настройки грузятся из окружения.
- Helper `load_settings` получает необязательный путь к файлу настроек.

**3. Установка и документация.**
- `deploy/agenda-local.service`: убрать `Environment=AGENDA_ENV_FILE=…`, `.env` находится по `BASE_DIR`.
- `.env.example`: в шапке — «скопируй в `.env` в корне репозитория (в git не попадает), `umask 077`»; ссылка на systemd `EnvironmentFile` для сервера остаётся.
- `deploy/README.md`:
  - шаг 2 — `(umask 077 && cp .env.example .env)`;
  - убрать все `AGENDA_ENV_FILE=…` и `export`;
  - ручной запуск без systemd — без переменной.
- `README.md`:
  - `create_token` и раздел разработки — без `AGENDA_ENV_FILE`;
  - для разработки — `.env` с `AGENDA_DEBUG=True`;
  - твою правку (убрана строка про SPEC/PLAN) сохраняю.
- `CLAUDE.md`:
  - строка Workflow про `~/.config/agenda/.env` заменяется: `.env` в корне, в git не попадает, агенты его не читают по глобальному правилу;
  - строка в Commands — то же самое.
- `PLAN.md`:
  - это дополнение записываю под шагом 7;
  - пункт «Env-файл читается, только если задан `AGENDA_ENV_FILE`» в шаге 0 помечаю «заменено 2026-12-01».
- Память `agenda-workflow` не про это. Отдельную запись не создаю: решение записано в `PLAN.md` и `CLAUDE.md`.

**Уточнения после критики (агент на Sonnet; Codex на лимите):**
- **Чтение `AGENDA_ENV_FILE`.** Раньше он читался через `env.str(default="")`, и это не отличает «не задан» от `""`. Теперь читается через `default=None`; значение из одних пробелов приравнивается к `""`. Короткий комментарий объясняет, зачем нужен режим `""`.
- **Сообщение об ошибке `SECRET_KEY`** называет файл, который был прочитан (после ревью). Существующий, но нечитаемый файл или каталог — `ImproperlyConfigured`, потому что `read_env` молча проглатывает такие ошибки.
- **Тест на путь по умолчанию**, третий случай: `AGENDA_ENV_FILE=""` при существующем `.env` файл не читает.
- **Канарейка в тестах.** `django.conf.settings.SECRET_KEY == "test-secret-key"` и `DEBUG is False`; тест громко упадёт, если настоящий `.env` протечёт в тесты.
- **Codex.** Он не подчиняется ни правилу «Secrets», ни hook, а `-s read-only` не мешает читать `./.env` внутри рабочего каталога. В `CLAUDE.md` в пункте про Codex пишу, что каждый промпт для `codex exec` и `codex review` начинается с запрета открывать `.env*`, кроме `.env.example`, и это остаточный риск. Так же пишу про `manage.py diffsettings` и `shell`: они показывают секреты, агентам их не запускать.
- **Старый `AGENDA_ENV_FILE`** в оболочке или юните продолжает работать: явная переменная важнее `.env` в корне.
- **Сервер.** Там `.env` в корне должен иметь права 600 и принадлежать пользователю сервиса; либо, как раньше, используется `EnvironmentFile` или `AGENDA_ENV_FILE`.
- **`PLAN.md`.** Пометку «заменено» получает и ручная проверка шага 0 (`AGENDA_ENV_FILE=<путь> … runserver`).
- **Проверка грепом** расширяется: ищу любой `AGENDA_ENV_FILE` и `export AGENDA`.
- **Коммиты.** Юнит и `.env.example` идут в коммит 1, остальная документация — в коммит 2.

**Учесть:** в корне уже лежит `.env`. Я его не открываю. После правки он начнёт подхватываться автоматически, поэтому проверь, что в нём актуальные значения.

**Не делаем:** поиск `.env` в текущем каталоге или выше по дереву, только `BASE_DIR`. Не трогаем: префикс `AGENDA_` и приоритет окружения над файлом.

**Проверка:**
- `uv run pytest`, `ruff check`, `ruff format --check`;
- `DJANGO_SETTINGS_MODULE=config.test_settings uv run manage.py check`;
- грепом убедиться, что `~/.config/agenda` и `AGENDA_ENV_FILE=~` остались только в истории `PLAN.md`.

Настоящий `.env` в корне не читаю и запуск с ним не проверяю — это делаешь ты: `uv run manage.py check` без переменных.

**Коммиты:**
1. Автозагрузка `.env` из корня + тесты.
2. Юнит, `.env.example`, оба README, CLAUDE.md, PLAN.md.

Твоя правка в `README.md` уйдёт во второй коммит вместе с моими.

#### Подплан установки через Docker и выката на сервер (решение 2026-12-02)

**Контекст.** Локальный MVP готов (шаг 9). Выкат нужен для шага 8. Решения пользователя от 2026-12-02:
- выкат на сервер возобновлён;
- вместо systemd — Docker, установка проще и кроссплатформенная.

Первый вариант этого подплана (systemd, unix-сокет, nginx отдаёт статику) отклонён до реализации. Строка «Не делаем: Docker» в подплане шага 7 отменена.

Исходные данные:
- сервер на Debian с nginx и certbot, не тот, где стоит блог;
- адрес — поддомен блога, в шаблонах плейсхолдер `agenda.example.com`;
- команды на сервере выполняешь ты по `deploy/README.md`, я готовлю файлы и разбираю ошибки по выводу команд.

**Схема.** Один `compose.yaml` для обоих режимов, режим задаёт только `.env`.
- Локально — Linux, macOS, Windows (Docker Desktop/WSL2). На сервере — Linux.
- Образ собирается на той же машине из checkout, поэтому архитектура (amd64 или arm64) совпадает с хостом. Реестр, CI и buildx multi-arch не нужны. Колёса для x86_64 и aarch64 в `uv.lock` есть у всех нативных зависимостей.
- В образе нет shell-скриптов: запуск и бэкап делают management-команды. Make и bash для установки не нужны.
- Статику отдаёт uvicorn (`SERVE_STATIC=True` в обоих режимах), `collectstatic` не нужен.
- На сервере хостовый nginx с certbot проксирует на `127.0.0.1:8765`.

**Готово, когда:**
- локально: `docker compose up -d --build` поднимает UI на `http://127.0.0.1:8765`, Claude Code работает с `/mcp`, нынешняя база перенесена;
- на сервере: UI открывается по HTTPS с логином, Claude Code работает с `https://<домен>/mcp` по токену;
- трассировка 500 видна в `docker compose logs app`;
- бэкап появился в томе.

**1. Логирование (код).** В `config/settings.py` нет `LOGGING`. По умолчанию консольный обработчик Django работает только при `DEBUG=True`, а при `DEBUG=False` трассировки 500 уходят в `mail_admins` с пустым `ADMINS`, то есть пропадают (`django/utils/log.py`). Исправление:
- один `StreamHandler` в stderr на `root`, поэтому пишут все логгеры: `django.request`, `backlog`, `mcp`;
- у `django` убирается консольный обработчик с фильтром `require_debug_true`, чтобы при `DEBUG=True` строки не дублировались;
- `disable_existing_loggers: False`, потому что uvicorn настраивает свои логгеры раньше Django;
- уровень задаётся через `AGENDA_LOG_LEVEL`, по умолчанию `INFO`.

Тест: исключение во view при `DEBUG=False` даёт запись `django.request` уровня ERROR с трассировкой. Сначала тест падает, потом исправление.

**2. `manage.py backup` (код).** Онлайн-бэкап через `sqlite3.backup`; путь к БД берётся из `settings.DATABASES`, не из аргумента.
- Каталог `--dir`, по умолчанию `<каталог БД>/backups`.
- Источник открывается read-only, поэтому опечатка в пути не создаст пустую базу.
- Файл `db-YYYY-MM-DD.sqlite3` пишется во временный `.tmp-<имя>` в том же каталоге, затем `os.replace`. Временное имя не попадает под шаблон ротации. Повторный запуск в тот же день атомарно заменяет копию. Остатки `.tmp-*` после сбоя удаляются при старте.
- Хранятся последние `--keep` (14) файлов. Удаляются только файлы по шаблону `db-*.sqlite3`.
- `--every 24h` — цикл для сервиса-спутника: бэкап сразу, потом раз в интервал. Ошибка одного прогона пишется в лог, цикл продолжается. Спутник стартует вместе с `app`, до `migrate`, поэтому пока файла БД нет, цикл проверяет его раз в минуту, а не ждёт сутки.
- Не SQLite в `DATABASES` — понятная ошибка.
- Тесты на файловой БД во `tmp_path`: копия читается и содержит данные; ротация; чужие файлы не тронуты; повтор в тот же день.

**3. `manage.py serve` (код).** Точка входа контейнера:
- сначала бэкап `pre-migrate-<хеш плана миграций>.sqlite3`, если выполнены два условия:
  - файл БД уже существует; это проверяется до любого обращения к `connection`, потому что подключение SQLite создаёт пустой файл;
  - есть непримененные миграции.

  Если такой файл уже есть, бэкап не повторяется: при падающей миграции и `restart: unless-stopped` цикл рестартов иначе вытеснил бы хорошие копии. Хранятся последние 5;
- затем `migrate --noinput` и `connections.close_all()`;
- затем `uvicorn.run("config.asgi:application", host, port, proxy_headers=True, forwarded_allow_ips="*")`.

Флаги `--host` (по умолчанию `0.0.0.0`) и `--port` (8000). `forwarded_allow_ips="*"`:
- запрос приходит из docker-proxy с адреса шлюза, а не с 127.0.0.1;
- без флага `scope["scheme"]` остаётся `http`, а MCP SDK на шаге 8 строит из него URL в метаданных OAuth;
- снаружи порт закрыт: он опубликован только на `127.0.0.1`.

Тест: порядок вызовов и аргументы uvicorn (подменённый `uvicorn.run`), бэкап только при непримененных миграциях и только один раз на план.

**4. Образ и compose.**
- `Dockerfile`:
  - `python:3.13-slim`;
  - uv копируется из `ghcr.io/astral-sh/uv:<версия>` с фиксированной версией;
  - сначала `uv sync --frozen --no-dev --no-install-project` по `pyproject.toml` и `uv.lock` (кешируемый слой), потом код;
  - переменные окружения:
    - `UV_COMPILE_BYTECODE=1`, `UV_LINK_MODE=copy`;
    - `UV_PYTHON_DOWNLOADS=never`, чтобы uv брал Python из образа;
    - `PYTHONUNBUFFERED=1`, иначе логи и вывод `create_token` задерживаются;
    - `PATH` на `.venv/bin`;
  - `--no-install-project` оставлен ради кешируемого слоя: проект не пакет (`package = false`);
  - пользователь `app`, каталог `/data` принадлежит ему;
  - `CMD ["python", "manage.py", "serve"]`.
- `.dockerignore`: `.env*` (кроме `.env.example`), `db.sqlite3*`, `.venv`, `.git`, кеши, `.coverage`.
- `compose.yaml`:
  - общая часть в `x-app: &app` (YAML-якорь), её берут оба сервиса:
    - `build: .`, `env_file: .env`;
    - `environment` с `AGENDA_DATABASE_URL=sqlite:////data/db.sqlite3` и `AGENDA_SERVE_STATIC=True`; они важнее `env_file`;
    - том;
    - `restart: unless-stopped`;
    - `init: true`: tini передаёт SIGTERM, и остановка обходится без 10-секундного kill;
  - сервис `app`: `ports: "127.0.0.1:${AGENDA_PORT:-8765}:8000"`;
  - сервис `backup`: `command: python manage.py backup --every 24h`, без портов. Без `env_file` настройки не загрузятся (нет `SECRET_KEY`), поэтому якорь обязателен;
  - named volume `data:/data`. Не bind mount: на macOS и Windows Docker Desktop пробрасывает папки хоста так, что блокировки SQLite и mmap `-shm` в режиме WAL работают ненадёжно.
- `.gitattributes`: `* text=auto eol=lf`, чтобы checkout на Windows не превращал файлы в CRLF.

**5. nginx (только сервер).** `deploy/nginx-agenda.conf` — блок `server` для `agenda.example.com` на порту 80; HTTPS и редирект добавит `certbot --nginx -d <домен>`. В блоке:
- `location ~ ^/mcp/?$` → `proxy_pass http://127.0.0.1:8765`, `proxy_buffering off`, `proxy_read_timeout 1h`, `proxy_http_version 1.1` с `Connection ""`;
- `location /` → тот же `proxy_pass`;
- заголовки `Host $host`, `X-Forwarded-Proto $scheme`, `X-Forwarded-For`; `client_max_body_size 1m`.

`/.well-known/` для шага 8 попадёт в `location /`.

**6. Документация и конфиг.**
- `deploy/README.md` целиком переписан: требования (Docker с compose v2; на Debian `docker.io` может быть без compose v2 и buildx, проверить `docker compose version`, иначе Docker CE), установка и обновление общие для обоих режимов, затем раздел «Сервер», бэкапы, перенос базы.
- Первая установка:
  1. `git clone`, `cd`;
  2. `cp .env.example .env`, заполнить ключ и секцию режима;
  3. `docker compose up -d --build`;
  4. `docker compose exec app python manage.py createsuperuser`;
  5. `docker compose exec app python manage.py create_token <name>`, затем `claude mcp add`.
- На сервере дополнительно:
  - DNS-запись;
  - конфиг nginx с доменом и `nginx -t`;
  - `certbot --nginx`;
  - `docker compose exec app python manage.py check --deploy`.
- Обновление: `git pull` и `docker compose up -d --build`, миграции сами.
- Бэкапы:
  - забрать на хост — `docker compose cp backup:/data/backups ./backups`;
  - `docker compose down -v` удаляет том вместе с бэкапами;
  - off-site копия — на тебе.
- Перенос нынешней локальной БД:
  1. онлайн-бэкап из нынешнего `~/.local/share/agenda/db.sqlite3`;
  2. остановить нынешний uvicorn на 8765;
  3. `docker compose create app` (том появится, сервис не запустится);
  4. `docker compose cp <файл> app:/data/db.sqlite3`;
  5. `docker compose run --rm --user root app chown app:app /data/db.sqlite3`: `cp` кладёт файл от root, и `app` не сможет в него писать;
  6. `docker compose up -d`.

  Онлайн-бэкап даёт один файл, без `-wal`. Путь в `cp` относительный: в путях `C:\…` двоеточие разбирается неоднозначно. Через stdin не копировать, PowerShell портит бинарный поток.
- `.env.example`:
  - подсказка для ключа: `docker run --rm python:3.13-slim python -c "import secrets; print(secrets.token_urlsafe(50))"`. Без `$`, иначе compose подставит переменную; работает на любой ОС без локального Python;
  - `AGENDA_DATABASE_URL` и `SERVE_STATIC` пометить «задаёт compose»; из секции server убрать `SERVE_STATIC=False` и `STATIC_ROOT`;
  - сохранять `.env` с LF: `.gitattributes` на него не действует, а Блокнот с CRLF добавит `\r` к значениям, например к `ALLOWED_HOSTS`. То же в README;
  - `AGENDA_PORT`, `AGENDA_LOG_LEVEL`;
  - в секции server — `SECURE_HSTS_SECONDS=300`: поднять до года, когда HTTPS проверен, потому что HSTS на год быстро не откатить;
  - убрать примечание про systemd `EnvironmentFile`.
- `README.md`: установка через Docker. Разработка остаётся на `uv run` с dev-конфигом через `AGENDA_ENV_FILE=<путь>`, потому что `.env` в корне теперь занят установкой: `uv run` на нём падает без `DATABASE_URL`, который задаёт compose. Тесты не затронуты, `config/test_settings.py` ставит `AGENDA_ENV_FILE=""`.
- `CLAUDE.md`:
  - «Install modes» и Commands — Docker;
  - агентам нельзя запускать `docker compose config`, `docker inspect` и `exec … env`: они печатают секреты, как `diffsettings`;
  - про `LOGGING`.
- `PLAN.md`:
  - у шага 7 пометка «Docker вместо systemd, 2026-12-02»;
  - у шага 8 снять «отложен».
- Память `install-modes` обновить.
- `deploy/agenda-local.service` больше не нужен — удаляешь ты.

**Не делаем:**
- реестр образов и CI;
- Caddy и Traefik: порты 80 и 443 на сервере у nginx;
- off-site бэкап, почту, Sentry;
- HEALTHCHECK: без swarm Docker не перезапускает контейнер по нему, а запрос пришлось бы подделывать под `ALLOWED_HOSTS` и SSL-редирект;
- Makefile и скрипты-мастера;
- OAuth (шаг 8).

**Проверка.**
- `uv run pytest`, `ruff check`, `ruff format --check`.
- Прогон Docker в копии репозитория в scratchpad. Копию делаю без `.env*`, со своим тестовым `.env`, отдельным именем проекта compose и `AGENDA_PORT`, не занятым твоим uvicorn:
  - `docker compose up -d --build`;
  - логин-страница и CSS;
  - `create_token` и `/mcp` (`list_projects`), `/mcp/`;
  - `X-Forwarded-Proto: https` при `USE_X_FORWARDED_PROTO` и `SECURE_SSL_REDIRECT`: нет редиректа, а `scope["scheme"]` в uvicorn равен `https` (временный лог);
  - трассировка 500 в `docker compose logs`;
  - бэкап появился, в том числе когда спутник стартовал раньше миграций; `restart` не теряет данные;
  - после первого создания том принадлежит `app`; перенос базы через `docker compose cp` и `chown` работает;
  - при повторных рестартах pre-migrate-бэкап делается один раз;
  - ключ с `$` и строки с CRLF в `.env` — проверить, что сделает compose, и записать в README.
- Прогон для другой архитектуры и на Windows/macOS не делаю, проверить не на чем. Кроссплатформенность держится на отсутствии shell-скриптов, named volume и LF.
- `nginx -t` для шаблона — если nginx есть локально, иначе проверяю глазами.
- Реальный выкат — твой шаг по README.

**Коммиты:**
1. Подплан в `PLAN.md`.
2. `LOGGING` + тест.
3. `manage.py backup` + тесты.
4. `manage.py serve` + тест.
5. `Dockerfile`, `.dockerignore`, `compose.yaml`, `.gitattributes`.
6. `deploy/nginx-agenda.conf`, `deploy/README.md`, `.env.example`, `README.md`, `CLAUDE.md`, пометки в `PLAN.md`.

**Критика (агент на Sonnet; у Codex лимит до 24.12) учтена:**
- `chown` после `docker compose cp`;
- pre-migrate-бэкап один раз на план миграций;
- спутник `backup` получает `env_file`, `restart` и `init` через якорь и ждёт появления БД;
- временный файл бэкапа вне шаблона ротации;
- из `.env.example` убраны `SERVE_STATIC=False` и `STATIC_ROOT`;
- `.env` с LF;
- `PYTHONUNBUFFERED`, `UV_PYTHON_DOWNLOADS=never`, `UV_LINK_MODE=copy`;
- `connections.close_all()` перед uvicorn.

Подтверждено по исходникам:
- `django.setup()` при импорте `config.asgi` повторно безопасен;
- `forwarded_allow_ips="*"` выставляет схему и для `/mcp`;
- `SECURE_SSL_REDIRECT` на `/mcp` не действует;
- WAL между двумя контейнерами на одном томе работает: ядро одно, uid один.

**Не согласен:** критик предлагал вместо сервиса-спутника cron на хосте. Оставляю спутник: cron нет на Windows.

### 8. OAuth для чат-коннектора (только серверный режим; следует за выкатом на сервер)
- Сначала свериться с актуальной документацией claude.ai Custom Connectors и MCP Auth: нужна ли Dynamic Client Registration или достаточно вручную заданных client_id/secret.
- Django — authorization server: `django-oauth-toolkit` (authorization code + PKCE), `/.well-known/oauth-authorization-server`, при необходимости — эндпоинт DCR.
- MCP — resource server: `/.well-known/oauth-protected-resource`, `WWW-Authenticate` в 401, проверка OAuth-токена наряду с Bearer-токенами из шага 4.
- **Готово, когда:** коннектор добавлен в claude.ai, логин проходит, из чата (в т.ч. iOS) создаётся запись.

### 9. Интеграция
- Добавить строку про Backlog-MCP в глобальную `CLAUDE.md`.
- Короткий README: что это, ссылка на установку (`deploy/README.md`), выпуск токена, подключение Claude Code, статус коннектора, разработка.

#### Подплан шага 9

**Контекст.** Шаг 8 (OAuth для чат-коннектора) нужен только в серверном режиме, а выкат на сервер отложен. Поэтому шаг 8 откладываем вместе с выкатом и переходим к шагу 9. После него локальный MVP закончен.

**Готово, когда:** в новой сессии Claude Code в другом проекте на просьбу «сохрани идею в бэклог» Claude вызывает `search_items`, затем `add_item`, и запись видна на доске. Это проверяешь ты, когда сервер `agenda` подключён локально по `deploy/README.md`.

**1. `README.md` в корне** — на английском, коротко, без копий из `deploy/README.md`:
- **Что это:** бэклог, который Claude ведёт через MCP, плюс Kanban UI. `SPEC.md` и `PLAN.md` — для разработки.
- **Установка:** одна фраза про два режима (локально — UI и Claude Code; сервер — ещё и чат) и ссылка на `deploy/README.md`. Таблицу не копирую.
- **Подключение Claude Code:**
  - `uv run manage.py create_token <name>` — токен печатается один раз, отзывается удалением в admin;
  - `claude mcp add --transport http --scope user agenda <url>/mcp --header …`, где `<url>` — `http://127.0.0.1:8765` локально или `https://<домен>` на сервере;
  - `--scope user` нужен, чтобы бэклог был доступен из любого проекта.
- **Коннектор claude.ai:** пока недоступен. Нужен серверный режим и OAuth (шаг 8); к `localhost` он не подключится.
- **Разработка:**
  - `uv sync`, `uv run pytest` (env-файл не нужен), `ruff`;
  - запуск uvicorn с `AGENDA_ENV_FILE` на файл вне репозитория, по образцу `.env.example`.
- **MCP-тулы:** одна строка с назначением — проекты, записи (добавить, искать, список, получить, изменить), заметки — и ссылка на `backlog/mcp_server.py`. Полный перечень не дублирую, он разъедется.

**2. `create_token`:** в подсказку команды добавить `--scope user`, чтобы она не расходилась с README. Тест `test_create_token_command_prints_the_token` проверяет `--scope user` в выводе.

**3. Глобальная `~/.claude/CLAUDE.md`** — вне репозитория, не коммитится. В конец добавляется раздел `## Backlog`:
> When I ask you to save an idea, feature, bug or TODO to my backlog, use the `agenda` MCP server (call `search_items` first to avoid duplicates). Never add items unprompted.

Остальные разделы не трогаю. Там, где сервер не подключён, правило безвредно.

**4. `PLAN.md`:**
- подплан под шагом 9;
- текст шага 9 уточнён (README без деплоя, деплой в `deploy/README.md`);
- шаг 8 помечен «отложен вместе с выкатом на сервер, решение 2026-12-01» — в одном заголовке с «(только серверный режим)».

**Не делаем:** шаг 8, лицензию, CI, бейджи, скриншоты.

**Проверка:**
- `uv run pytest`, `ruff check`, `ruff format --check`;
- команды README сверены с кодом: `create_token` принимает позиционный `name`, порт 8765, `--scope user`;
- ссылки в README ведут на существующие файлы.

**Коммиты:**
1. Подплан в `PLAN.md` и пометка шага 8.
2. `--scope user` в подсказке `create_token`.
3. `README.md`.

Глобальный `CLAUDE.md` правлю без коммита и показываю diff.

**Критика (агент на Sonnet вместо Codex) учтена:** README не копирует таблицу и пошаговую установку; явное «коннектор пока недоступен»; `--scope user` и в `create_token`; формулировка для CLAUDE.md начинается с триггера; критерий «готово» через живую сессию; `create_token` без флагов. **Не согласен:** «в списке тулов нет `list_items`» — он там был; но перечень всё равно заменён ссылкой.
