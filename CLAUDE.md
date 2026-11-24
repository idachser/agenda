# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Personal backlog system: Claude (claude.ai chat, iOS, Claude Code) stores projects, ideas, features and bugs via an MCP server; a Django Kanban UI shows them. `SPEC.md` is the requirements (German), `PLAN.md` is the step-by-step implementation plan with decisions and per-step subplans. Read both before starting a step. Phase 2 (ACP client) is out of scope — do not build it.

## Workflow

- Work step by step from `PLAN.md`. Before each step, write its subplan into `PLAN.md` under that step, get it critiqued by Codex (`codex exec -s read-only`), then wait for user approval before coding.
- After implementing: tests + ruff, then review with `/code-review` and `codex review` (Codex is read-only, never lets it edit). Present findings merged, marking agreement/disagreement.
- Several small logical commits per step, made only after review and the user's OK. Work on `main` (user's explicit choice for this repo).
- The local dev env file lives outside the repo (`~/.config/agenda/.env`, path passed via env var) so no agent can read it; `.env.example` in the repo documents the variables.

## Commands

uv project, Python 3.13, Django 6.1. Settings read env vars, all prefixed `AGENDA_`; locally set `AGENDA_ENV_FILE` to an env file outside the repo (see `.env.example`).

- `uv sync` — install deps (`uv sync --frozen` on the server)
- `uv run pytest` — all tests (uses `config.test_settings`, no env file needed); single test: `uv run pytest backlog/tests/test_smoke.py::test_admin_login_page_renders`
- `uv run ruff check` / `uv run ruff format`
- `DJANGO_SETTINGS_MODULE=config.test_settings uv run manage.py check` — check without an env file
- `uv run manage.py runserver` / `uv run uvicorn config.asgi:application` — run (from step 3 the ASGI entry also serves `/mcp`)

## Architecture (decided)

- **Single ASGI process.** A thin ASGI dispatcher routes `/mcp` to FastMCP's `streamable_http_app()` and everything else to Django's ASGI app. Django's ASGI handler does not handle lifespan, so the dispatcher must run the FastMCP session manager (or FastMCP runs with `stateless_http=True`). ORM calls from async MCP tools go through `sync_to_async`.
- **`backlog/services.py` holds all business logic.** MCP tools and UI views are thin wrappers over it — never put logic directly in tools or views.
- **Item keys** (`BLOG-12`) are allocated atomically from `Project.next_number`; `Project.key_prefix` is auto-derived from the last slug segment (letters only, uppercase, ≤6 chars, digit suffix on collision) and editable only while the project has no items.
- **Auth:** UI uses Django auth (single user). `/mcp` is never unauthenticated: hashed Bearer tokens (`ApiToken`) for Claude Code; OAuth (Django as authorization server via django-oauth-toolkit, MCP as resource server) for the claude.ai connector — the last step.
- **MCP tool design:** descriptions drive when Claude calls a tool, so write them carefully; `add_item` must tell Claude to call `search_items` first; responses stay compact (key, title, status), full detail only via `get_item`.
- **Deployment:** Debian server, uvicorn under systemd behind existing nginx with HTTPS; nginx must disable buffering for `/mcp`. SQLite in WAL mode.
