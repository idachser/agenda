# Agenda

A personal backlog that Claude keeps for you. Claude stores projects, ideas, features,
bugs and TODOs through an MCP server, and a Kanban board shows them in the browser.
`SPEC.md` holds the requirements and `PLAN.md` the implementation plan.

## Install

Agenda runs either locally on `127.0.0.1` (board and Claude Code on that machine) or on a
server behind nginx with HTTPS (reachable from anywhere, needed for the claude.ai
connector). Both are described in [deploy/README.md](deploy/README.md).

## Connect Claude Code

Create a token for each machine. It is printed only once, and you revoke it by deleting it in
the admin of your install (e.g. `http://127.0.0.1:8765/admin/`). Like every `manage.py`
command, it needs the env file of the install:

```sh
AGENDA_ENV_FILE=~/.config/agenda/.env uv run manage.py create_token laptop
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

Not available yet. The connector calls the MCP server from Anthropic's cloud, so it needs
the server install and OAuth (step 8 of `PLAN.md`); it cannot reach `localhost`.

## Development

Python 3.13 and [uv](https://docs.astral.sh/uv/):

```sh
uv sync
uv run pytest                  # needs no env file
uv run ruff check && uv run ruff format --check
```

To run a development server, copy `.env.example` to a file outside the repository (e.g.
`~/.config/agenda/dev.env`), fill in `AGENDA_SECRET_KEY` and set `AGENDA_DEBUG=True`. With
DEBUG and no `AGENDA_DATABASE_URL`, the database is `db.sqlite3` in the checkout and
uvicorn serves the static files:

```sh
export AGENDA_ENV_FILE=~/.config/agenda/dev.env
uv run manage.py migrate
uv run uvicorn config.asgi:application   # http://127.0.0.1:8000
```

It runs on port 8000, so it doesn't clash with an installed service on 8765. `runserver`
serves only the Django part, without `/mcp`.
