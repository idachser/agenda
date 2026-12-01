# Installing Agenda

Agenda runs as one process: uvicorn serves the Kanban UI and the MCP endpoint `/mcp`.
Choose where it runs:

|                                   | Local (`127.0.0.1`)    | Server (nginx + HTTPS) |
|-----------------------------------|------------------------|------------------------|
| Kanban UI                         | this machine only      | from anywhere          |
| Claude Code                       | on this machine        | on any machine         |
| claude.ai chat and iOS connector  | no                     | yes (OAuth, step 8)    |

The chat connector calls `/mcp` from Anthropic's cloud, so it needs a public HTTPS URL;
it cannot reach `localhost`.

Both modes need Python 3.13 and [uv](https://docs.astral.sh/uv/), and read settings from
`AGENDA_*` environment variables. `.env.example` lists them, split into a section for
each mode.

## Local

The commands assume the checkout lives in `~/code/agenda`; adjust the paths if not.

1. Install the dependencies:

   ```sh
   cd ~/code/agenda
   uv sync --frozen
   ```

2. Create `.env` in the checkout (git ignores it). In it, fill in `AGENDA_SECRET_KEY` (the
   command to generate one is in the file), uncomment `AGENDA_DATABASE_URL` with `<user>`
   replaced by your user name, and uncomment the "local" section:

   ```sh
   mkdir -p ~/.local/share/agenda
   (umask 077 && cp .env.example .env)
   $EDITOR .env
   ```

3. Create the database, your login and a token for Claude Code:

   ```sh
   uv run manage.py migrate
   uv run manage.py createsuperuser
   uv run manage.py create_token laptop   # printed once
   ```

4. Run it as a systemd user service. Replace `/path/to/agenda` in the unit first:

   ```sh
   mkdir -p ~/.config/systemd/user
   sed "s|/path/to/agenda|$HOME/code/agenda|g" deploy/agenda-local.service \
     > ~/.config/systemd/user/agenda.service
   systemctl --user daemon-reload
   systemctl --user enable --now agenda
   loginctl enable-linger "$USER"   # otherwise it starts only once you log in
   ```

   Without systemd (e.g. macOS), run the same command by hand:
   `.venv/bin/uvicorn config.asgi:application --host 127.0.0.1 --port 8765`.

5. Open <http://127.0.0.1:8765/> and log in. Connect Claude Code:

   ```sh
   claude mcp add --transport http --scope user agenda http://127.0.0.1:8765/mcp \
     --header "Authorization: Bearer agd_..."
   ```

Logs: `journalctl --user -u agenda`.

### Updating

```sh
cd ~/code/agenda
git pull
uv sync --frozen
uv run manage.py migrate
systemctl --user restart agenda
```

Installs set up before the env file moved into the checkout keep it in
`~/.config/agenda/.env`, and their unit sets `AGENDA_ENV_FILE`. Move the file to `.env` in
the checkout and copy the unit again (step 4), or every `manage.py` command reads a
different config than the service.

### Backup

The database runs in WAL mode, so copying the file alone can lose recent writes. Use
SQLite's online backup instead:

```sh
uv run python - ~/.local/share/agenda/db.sqlite3 ~/agenda-backup.sqlite3 <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)  # a wrong path fails
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()
PY
```

## Server

Ready-made templates for the server come with the actual rollout. What the setup needs:

- **Env file:** use the "server" section of `.env.example`. Either a `.env` in the checkout,
  mode 600 and owned by the service user, or a systemd `EnvironmentFile`.
  - `AGENDA_ALLOWED_HOSTS` holds the exact domain: `/mcp` builds its Host check from it and rejects wildcards.
  - `AGENDA_CSRF_TRUSTED_ORIGINS` is `https://<domain>`.
  - Turn on the `X-Forwarded-Proto` and secure-cookie flags.
  - Keep the database outside the checkout, for example in `/var/lib/agenda/`.
- **Process:** run a system unit as a dedicated user. Start uvicorn on a unix socket, e.g. `--uds /run/agenda/agenda.sock` with `RuntimeDirectory=agenda`, and make the socket readable by nginx's group.
  - Use `.venv/bin/uvicorn` here too.
- **nginx:**
  - Terminate HTTPS.
  - Proxy to the socket with `Host` and `X-Forwarded-Proto` set.
  - Serve `/static/` from `AGENDA_STATIC_ROOT` (`uv run manage.py collectstatic`).
  - For `/mcp`, set `proxy_buffering off` and long `proxy_read_timeout`.
- **Updating:** same steps as the local install, plus `collectstatic` before the restart.
- **Check:** `uv run manage.py check --deploy` with the production env file.
- **Backup:** the online backup above, run daily from a systemd timer or cron.
