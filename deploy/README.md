# Installing Agenda

Agenda runs in Docker: one container serves the Kanban UI and the MCP endpoint `/mcp`, a
second one backs up the database once a day. The same `compose.yaml` covers both modes;
`.env` decides which one you get.

|                                   | Local                  | Server (nginx + HTTPS) |
|-----------------------------------|------------------------|------------------------|
| Kanban UI                         | this machine only      | from anywhere          |
| Claude Code                       | on this machine        | on any machine         |
| claude.ai chat and iOS connector  | no                     | yes (OAuth)            |

The chat connector calls `/mcp` from Anthropic's cloud, so it needs a public HTTPS URL;
it cannot reach `localhost`.

The commands are the same on Linux, macOS and Windows (PowerShell). The image is built on
your machine, so it matches its architecture (x86-64 or ARM).

## Requirements

- Git.
- Docker with Compose v2: Docker Desktop on macOS and Windows, Docker Engine on Linux.
  `docker compose version` must work. Debian's own `docker.io` package may lack Compose v2
  and buildx; install Docker CE from docker.com if it does.
- Server mode also needs a domain pointing at the server, and nginx with certbot.

## Install

1. Get the code:

   ```sh
   git clone <repository url> agenda
   cd agenda
   ```

2. Create `.env` from the template (git ignores it; keep it readable only by you on a
   server, e.g. `chmod 600 .env`):

   ```sh
   cp .env.example .env
   ```

   In it, set `AGENDA_SECRET_KEY` (the command to generate one is in the file) and uncomment
   the section of your mode. In server mode, replace `agenda.example.com` with your domain.
   Save it with LF line endings, and keep `$` out of values (see the file's header).

3. Build and start:

   ```sh
   docker compose up -d --build
   ```

   The database is created on first start; the containers restart with Docker.

4. Create your login:

   ```sh
   docker compose exec app python manage.py createsuperuser
   ```

5. Create a token for Claude Code (printed once; revoke it by deleting it in the admin):

   ```sh
   docker compose exec app python manage.py create_token laptop
   ```

   Register it for all your projects, with `<url>` being `http://127.0.0.1:8765` locally or
   `https://<your domain>` on a server:

   ```sh
   claude mcp add --transport http --scope user agenda <url>/mcp --header "Authorization: Bearer agd_..."
   ```

Locally, open <http://127.0.0.1:8765/> and log in. Another port: set `AGENDA_PORT` in `.env`.

## Server

After the install steps above, on the server:

1. Point the domain's DNS record (A/AAAA) at the server.
2. Install the nginx site, with your domain in place of `agenda.example.com`. Where it goes
   depends on how your nginx includes sites (`grep include /etc/nginx/nginx.conf`). With
   `conf.d/*.conf` (nginx.org packages):

   ```sh
   sed "s/agenda.example.com/<your domain>/" deploy/nginx-agenda.conf \
     | sudo tee /etc/nginx/conf.d/agenda.conf > /dev/null
   ```

   With `sites-enabled/*` (Debian's package), write it to
   `/etc/nginx/sites-available/agenda` instead and link it:
   `sudo ln -s /etc/nginx/sites-available/agenda /etc/nginx/sites-enabled/agenda`. Then:

   ```sh
   sudo nginx -t && sudo systemctl reload nginx
   ```

   nginx serves every site on the host from ports 80 and 443, so other services belong
   behind it the same way: each on its own `127.0.0.1` port with its own site file.

3. Get the certificate; certbot adds HTTPS and the redirect from http to the site:

   ```sh
   sudo certbot --nginx -d <your domain>
   ```

4. Check the settings and open `https://<your domain>/`:

   ```sh
   docker compose exec app python manage.py check --deploy
   ```

   `AGENDA_SECURE_HSTS_SECONDS` starts at 300. Once HTTPS works, raise it to `31536000`
   and run `docker compose up -d`.

5. For the claude.ai connector, set `AGENDA_PUBLIC_URL=https://<your domain>` in `.env`,
   run `docker compose up -d`, and add the connector as described in the main README.

The nginx site limits login attempts (`/login/` and `/admin/login/`) to 5 a minute per
address, with a burst of 5; more get `429`. Django itself has no such limit, so keep it.
It also limits OAuth client registration (`/register`) to 10 a minute per address. After a
change to `deploy/nginx-agenda.conf`, install it again as in step 2: deploys do not touch
nginx.

The container's port is bound to `127.0.0.1` only, so it is reachable through nginx alone.
Docker's port publishing bypasses firewalls such as ufw, which is why it must stay that way.

## Updating

```sh
git pull
docker compose up -d --build
```

On a server with automatic deploys (below), a push to `main` does this for you.

Migrations run on start. If there are any, the database is first copied to
`backups/pre-migrate-<hash>.sqlite3`. Old images pile up; `docker image prune` removes them.

## Automatic deploys

`.github/workflows/ci.yml` runs the tests, ruff and an image build on every push and pull
request. On a push to `main` that passes, it connects to the server over SSH, where the key
may run nothing but `deploy/deploy.sh`. The script checks out exactly the commit that was
tested (it must be on `origin/main`), runs `docker compose up -d --build` and waits until
the app listens. If that fails, it goes back to the previous commit and starts that again;
migrations already applied stay applied, and `backups/pre-migrate-*.sqlite3` in the data
volume holds the database from before them. `.env` and the data volume stay as they are.
Local changes to tracked files in the server's checkout are discarded, so change the
server only through git.

One-time setup, for the server user that owns the checkout and may run `docker`:

0. The script runs `git fetch` without your SSH agent, so the checkout must fetch on its
   own. For this public repository, use HTTPS:

   ```sh
   git remote set-url origin https://github.com/idachser/agenda.git
   git fetch origin   # must work without asking for anything
   ```

1. Create a key for this repository only, anywhere (here on your machine):

   ```sh
   ssh-keygen -t ed25519 -N "" -C agenda-deploy -f agenda-deploy
   ```

2. On the server, add the public key (`agenda-deploy.pub`) to that user's
   `~/.ssh/authorized_keys`, restricted to the deploy script. One line, with the path to
   your checkout:

   ```
   restrict,command="sh /path/to/agenda/deploy/deploy.sh" ssh-ed25519 AAAA... agenda-deploy
   ```

3. Store the connection in the repository's GitHub secrets (`gh` asks for the values it
   does not read from a file):

   ```sh
   gh secret set DEPLOY_SSH_KEY < agenda-deploy
   ssh-keyscan -t ed25519 <server> | gh secret set DEPLOY_KNOWN_HOSTS
   gh secret set DEPLOY_HOST    # the server's name or IP
   gh secret set DEPLOY_USER    # the user from step 2
   ```

   If sshd listens on another port than 22, also `gh secret set DEPLOY_PORT` and scan
   with `ssh-keyscan -p <port> …`.

   Compare the scanned host key with the server's own
   (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` there) before trusting it.

4. Delete the private key file `agenda-deploy` on your machine; GitHub keeps the only copy.

A failed deploy shows in the workflow run; the app's own errors are in
`docker compose logs app` on the server.

## Logs

```sh
docker compose logs -f app
```

Errors, including tracebacks of 500 responses, are there. `AGENDA_LOG_LEVEL` sets the level.

## Backups

The `backup` container copies the database every 24 hours to
`/data/backups/db-YYYY-MM-DD.sqlite3` in the data volume and keeps the newest 14. They live
in the same volume as the database, so copy them elsewhere now and then:

```sh
docker compose cp backup:/data/backups ./backups
```

`docker compose down -v` deletes the volume with the database and its backups; plain
`docker compose down` keeps it.

## Restoring or moving a database

To restore a backup, or to move the database of an install made before Docker:

1. If the source is a live database, take an online copy first; copying the file alone can
   miss recent writes. For the old local install on Linux (stop it afterwards with
   `systemctl --user disable --now agenda`; its unit file then can go):

   ```sh
   uv run python - ~/.local/share/agenda/db.sqlite3 agenda-old.sqlite3 <<'PY'
   import sqlite3, sys
   src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)  # a wrong path fails
   dst = sqlite3.connect(sys.argv[2])
   src.backup(dst)
   dst.close()
   src.close()
   PY
   ```

2. Stop the containers and copy the file into the volume. Use a relative path: in
   `C:\...` the colon is mistaken for a container name. `docker compose create` makes the
   volume on a fresh install without starting anything.

   ```sh
   docker compose stop
   docker compose create app
   docker compose cp agenda-old.sqlite3 app:/data/db.sqlite3
   ```

3. The copy keeps your user's owner id, so hand it to the container's user. Leftover
   `-wal` and `-shm` files belong to the replaced database and would be applied to the new
   one, so they go too. Then start:

   ```sh
   docker compose run --rm --no-deps --user root app sh -c "chown app:app /data/db.sqlite3 && rm -f /data/db.sqlite3-wal /data/db.sqlite3-shm"
   docker compose up -d
   ```

## Moving a local install to a server

The whole database moves as one file, so the server's own database is **replaced**, not
merged: do this on a fresh server install, before you add anything there. The server must
run the same code version as the local install or a newer one; older databases are migrated
on start.

1. Locally, take an online copy inside the container and copy it out (use the file name the
   first command prints):

   ```sh
   docker compose exec app python manage.py backup
   docker compose cp app:/data/backups/db-YYYY-MM-DD.sqlite3 ./agenda.sqlite3
   ```

2. Copy `agenda.sqlite3` to the server's checkout (for example with `scp`) and follow steps 2
   and 3 of [Restoring or moving a database](#restoring-or-moving-a-database) there, with
   `agenda.sqlite3` in place of `agenda-old.sqlite3`.

What comes along: projects, items with their keys and notes, your login and password, and
the tokens. Login sessions don't, since the server has its own `AGENDA_SECRET_KEY`: log in
once more.

The old tokens keep working, but they now open your backlog from the internet. Delete them
in the admin, create a new one on the server and point Claude Code at it:

```sh
docker compose exec app python manage.py create_token laptop
claude mcp remove --scope user agenda
claude mcp add --transport http --scope user agenda https://<your domain>/mcp --header "Authorization: Bearer agd_..."
```

Stop the local install with `docker compose stop` so nothing is written there by mistake.
