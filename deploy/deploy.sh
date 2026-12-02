#!/bin/sh
# Server only; see deploy/README.md, "Automatic deploys".
set -eu

wait_ready() {
    # serve applies migrations before uvicorn listens, so an open port means the app is up.
    # A port check rather than an HTTP request: one would need a Host from ALLOWED_HOSTS.
    for _ in $(seq 1 30); do
        if docker compose exec -T app python -c '
import socket
socket.create_connection(("127.0.0.1", 8000), timeout=3).close()
' >/dev/null 2>&1; then
            return 0
        fi
        sleep 2
    done
    return 1
}

up() {
    docker compose up -d --build --remove-orphans && wait_ready
}

# Wrapped in a function so the shell has read the whole script before git reset rewrites it.
main() {
    cd "$(dirname "$0")/.."

    # The forced command ignores what the client asks for, but CI sends the commit it
    # tested; deploying origin/main instead could ship a newer, untested push.
    target=${SSH_ORIGINAL_COMMAND:-}
    case $target in
        *[!0-9a-f]* | "") echo "Expected the commit SHA to deploy, got: '$target'" >&2; exit 2 ;;
    esac
    [ ${#target} -eq 40 ] || { echo "Expected a full 40-character SHA" >&2; exit 2; }

    git fetch --quiet origin main
    if ! git merge-base --is-ancestor "$target" origin/main; then
        echo "$target is not on origin/main" >&2
        exit 2
    fi

    previous=$(git rev-parse HEAD)
    git reset --hard --quiet "$target"

    if ! up; then
        # Migrations already applied stay applied; serve backed the database up before them
        # (backups/pre-migrate-*.sqlite3 in the data volume).
        echo "Deploy of $target failed, rolling back to $previous" >&2
        git reset --hard --quiet "$previous"
        up || echo "Rollback did not come up either; see docker compose logs app" >&2
        exit 1
    fi

    docker image prune -f >/dev/null
    echo "Deployed $(git rev-parse --short HEAD)"
}

main "$@"
exit
