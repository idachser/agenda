# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Personal backlog system: Claude (claude.ai chat, iOS, Claude Code) stores projects, ideas, features and bugs via an MCP server; a Django Kanban UI shows them. `SPEC.md` is the requirements (German), `plans/PLAN.md` is the plan of the remaining steps with per-step subplans (local only: `plans/` is gitignored). Read both before starting a step. `plans/archive/` holds finished plans (`PLAN-phase1-mvp.md`: steps 0–7 and 9 with all decisions and critique); don't read them unless a question needs that history. Phase 2 (ACP client) is out of scope — do not build it.

## Workflow

- Work step by step from `plans/PLAN.md`. Before each step, write its subplan into `plans/PLAN.md` under that step, get it critiqued by Codex (`codex exec -s read-only`), then wait for user approval before coding.
- After implementing: tests + ruff, then review with `/code-review` and `codex review` (Codex is read-only, never lets it edit). Codex is not bound by the secrets rule or hook, so every Codex prompt must forbid opening `.env*` other than `.env.example`. Present findings merged, marking agreement/disagreement.
- Several small logical commits per step, made only after review and the user's OK. Work on `main` (user's explicit choice for this repo).
- Settings read `.env` in the repo root (gitignored; `.env.example` documents the variables). Agents never open it, exclude `.env*` from repo-wide searches (`grep -r --exclude='.env*'`), and never run `manage.py diffsettings` or `shell`, `docker compose config`, `docker inspect` or `docker compose exec … env`, which expose its values.

## Commands

uv project, Python 3.13, Django 6.1. Settings read env vars, all prefixed `AGENDA_`; they come from the environment and from `.env` in the repo root (`AGENDA_ENV_FILE=<path>` reads another file, an empty value none, which the tests use). The root `.env` belongs to the Docker install, so a dev server outside Docker uses `AGENDA_ENV_FILE`.

- `docker compose up -d --build` — install or update (both modes); `docker compose exec app python manage.py <cmd>` for `createsuperuser`, `create_token`, `check --deploy`; `docker compose logs app`
- CI/CD (`.github/workflows/ci.yml`): tests, ruff and an image build on every push and PR; a green push to `main` deploys to the server over SSH, where the deploy key's forced command runs `deploy/deploy.sh` with the tested SHA (reset to it, `docker compose up -d --build`, port probe, rollback to the previous commit on failure). So pushing `main` deploys — confirm with the user first.
- `uv sync` — install deps
- `uv run pytest` — all tests (uses `config.test_settings`, no env file needed); single test: `uv run pytest backlog/tests/test_smoke.py::test_admin_login_page_renders`
- `uv run ruff check` / `uv run ruff format`
- `DJANGO_SETTINGS_MODULE=config.test_settings uv run manage.py check` — check without an env file
- `uv run uvicorn config.asgi:application` — run UI and `/mcp` (`runserver` serves only Django, without `/mcp`; static files only with `AGENDA_SERVE_STATIC`, which defaults to `AGENDA_DEBUG`; templates are cached, so restart after editing them)
- `uv run manage.py create_token <name>` — create a Bearer token for `/mcp` (printed once; revoke by deleting it in admin)

## Architecture (decided)

- **Single ASGI process.** `config/asgi.py` routes exactly `/mcp` to the MCP server's `streamable_http_app()` (mcp 2.x: `MCPServer` from `mcp.server.mcpserver`, formerly FastMCP; stateless, JSON responses) and everything else to Django. Django's handler rejects lifespan, so lifespan goes to the MCP app, which starts its session manager — required even when stateless, and only once per app, hence `build_application()`. Django's `ALLOWED_HOSTS` doesn't cover `/mcp`; the SDK's Host/Origin check is built from it. Tools in `backlog/mcp_server.py` call services through `sync_to_async` and build response dicts inside the sync function.
- **`backlog/services.py` holds all business logic.** MCP tools and UI views are thin wrappers over it — never put logic directly in tools or views.
- **Item keys** (`BLOG-12`) are allocated atomically from `Project.next_number`; `Project.key_prefix` is auto-derived from the last slug segment (letters only, uppercase, ≤6 chars, digit suffix on collision) and editable only while the project has no items.
- **Auth:** UI uses Django auth (single user). `/mcp` is never unauthenticated: hashed Bearer tokens (`ApiToken`, SHA-256 of an `agd_` token, checked by `ApiTokenVerifier` through the SDK's own `token_verifier`/`AuthSettings`, which answers 401 before the Host/Origin check) for Claude Code; OAuth (Django as authorization server via django-oauth-toolkit, MCP as resource server) for the claude.ai connector — the last step.
- **MCP tool design:** descriptions drive when Claude calls a tool, so write them carefully; `add_item` must tell Claude to call `search_items` first; responses stay compact (key, title, status), full detail only via `get_item`.
- **Kanban UI:** Django templates, htmx and SortableJS vendored in `static/vendor/` (versions in its README, no CDN). htmx only for drag & drop (`POST /items/<key>/move/` with the anchor `before`, answered by OOB counters and sidebar) and Done's "show more"; item edit, notes and create are plain forms with POST → redirect. Views use the local `login_required` in `backlog/views.py`, which answers HTMX requests with 401 + `HX-Redirect`. The edit form posts hidden initial values and saves only changed fields, so it never reverts what Claude changed meanwhile. Projects are created at `/projects/new/` (archiving and editing stay in admin). The theme (Auto/Light/Dark) lives only in the browser's `localStorage`; an inline script in `<head>` applies it before the CSS, and the dark tokens in `app.css` exist twice (forced and system) and must stay identical.
- **Install modes** (`deploy/README.md`): Docker in both, one `compose.yaml`, cross-platform (Linux, macOS, Windows), image built locally; no shell scripts in the install path. `manage.py serve` is the container command (pre-migrate backup, `migrate`, uvicorn with `forwarded_allow_ips="*"`, safe only because the port is published on `127.0.0.1`); a `backup` service runs `manage.py backup --every 24h`. Data in the named volume `/data` (not a bind mount: SQLite WAL is unreliable on Docker Desktop's shared folders); uvicorn serves static itself. Local: UI and Claude Code only, `127.0.0.1:8765`. Server: host nginx + certbot proxying to `127.0.0.1:8765` (`deploy/nginx-agenda.conf`), needed for the claude.ai connector and OAuth. SQLite runs in WAL mode (`init_command` in settings). `LOGGING` sends everything to stderr regardless of DEBUG.
