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
   - Env-файл читается, только если задан `AGENDA_ENV_FILE` (локально — файл вне репозитория, например в `~/.config/agenda/`); на сервере переменные приходят из systemd `EnvironmentFile`.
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
**Проверка (пользователь, вручную):** создать env-файл по `.env.example` и запустить `AGENDA_ENV_FILE=<путь> uv run manage.py runserver`.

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
- Почта сейчас захардкожена в консоль (`MAILERS`); если понадобится отправка (сброс пароля, письма об ошибках) — вынести backend в env.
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
