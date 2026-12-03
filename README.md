# Agenda

A personal backlog that Claude keeps for you. Claude stores projects, ideas, features,
bugs and TODOs through an MCP server, and a Kanban board shows them in the browser.

## Install

Agenda runs in Docker on Linux, macOS or Windows, either locally on `127.0.0.1` (board and
Claude Code on that machine) or on a server behind nginx with HTTPS (reachable from
anywhere, needed for the claude.ai connector). Both are described in
[deploy/README.md](deploy/README.md); in short:

```sh
cp .env.example .env          # then fill it in
docker compose up -d --build
docker compose exec app python manage.py createsuperuser
```

## Connect Claude Code

Create a token for each machine. It is printed only once, and you revoke it by deleting it in
the admin of your install (e.g. `http://127.0.0.1:8765/admin/`):

```sh
docker compose exec app python manage.py create_token laptop
```

Then register the server for all your projects (`--scope user`), with `<url>` being
`http://127.0.0.1:8765` locally or `https://<your domain>` on a server:

```sh
claude mcp add --transport http --scope user agenda <url>/mcp \
  --header "Authorization: Bearer agd_..."
```

To keep the token out of your shell history, start the command with a space; this works
only if your shell ignores such lines (bash `HISTCONTROL=ignorespace`, zsh
`setopt HIST_IGNORE_SPACE`).

The tools cover projects, items (add, search, list, get, update) and notes; their
descriptions in [backlog/mcp_server.py](backlog/mcp_server.py) tell Claude when to use them.

## claude.ai chat and iOS

Needs the server install with `AGENDA_PUBLIC_URL` set, because the connector calls the MCP
server from Anthropic's cloud and cannot reach `localhost`. In claude.ai, open Settings →
Connectors → Add custom connector and enter `https://<your domain>/mcp`. Claude registers
itself, sends you to Agenda's login and asks you to allow access once; the connector then
works in the chat, the desktop app and on iOS. Connected clients and their tokens are listed
in the admin, where deleting one disconnects it.

Other MCP clients with OAuth (ChatGPT, Codex, opencode, Gemini CLI) connect the same way,
with no setup. The consent page shows where it sends you after your answer and warns when
that is not a known app (`KNOWN_APP_DOMAINS` in `backlog/oauth/store.py`) or this computer.
Allow only a connection you have just started yourself: anyone can register an app and send
you a link to that page. Clients that accept a header can use a `create_token` token instead,
as Claude Code does.

## Development

Python 3.13 and [uv](https://docs.astral.sh/uv/):

```sh
uv sync
uv run pytest                  # needs no env file
uv run ruff check && uv run ruff format --check
```

To run a development server without Docker, create an env file with `AGENDA_SECRET_KEY`
and `AGENDA_DEBUG=True` and point `AGENDA_ENV_FILE` at it. Settings would otherwise read
`.env` in the repository root, which belongs to the Docker install and lacks the database
URL that `compose.yaml` adds. With DEBUG and no `AGENDA_DATABASE_URL`, the database is
`db.sqlite3` in the checkout and uvicorn serves the static files:

```sh
export AGENDA_ENV_FILE=~/agenda-dev.env
uv run manage.py migrate
uv run uvicorn config.asgi:application   # http://127.0.0.1:8000
```

It runs on port 8000, so it doesn't clash with an install on 8765. `runserver` serves
only the Django part, without `/mcp`.
