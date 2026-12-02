import hashlib
import logging

import uvicorn
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection, connections
from django.db.migrations.executor import MigrationExecutor

from backlog.management.commands import backup

logger = logging.getLogger(__name__)

PRE_MIGRATE_PREFIX = "pre-migrate-"
PRE_MIGRATE_KEEP = 5


def pending_migrations() -> list[str]:
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return [f"{migration.app_label}.{migration.name}" for migration, _ in plan]


def backup_before_migrate() -> None:
    """Back up an existing database once per set of pending migrations.

    Named after the plan rather than the time: if a migration keeps failing, the container
    restarts in a loop, and a new copy per start would rotate the good ones away.
    """
    if settings.DATABASES["default"]["ENGINE"] != "django.db.backends.sqlite3":
        return
    source = backup.database_path()
    # Checked before touching `connection`: connecting creates an empty database file.
    if not source.exists():
        return
    pending = pending_migrations()
    if not pending:
        return
    digest = hashlib.sha256(",".join(pending).encode()).hexdigest()[:12]
    directory = source.parent / "backups"
    target = directory / f"{PRE_MIGRATE_PREFIX}{digest}.sqlite3"
    if target.exists():
        logger.info("Pre-migrate backup %s already exists", target)
        return
    backup.remove_stale_temp_files(directory, PRE_MIGRATE_PREFIX)
    backup.write_backup(source, target)
    backup.rotate(directory, PRE_MIGRATE_PREFIX, PRE_MIGRATE_KEEP)
    logger.info("Backed up %s to %s before %d migration(s)", source, target, len(pending))


class Command(BaseCommand):
    help = "Apply migrations, then serve the UI and /mcp with uvicorn (the container's command)."

    def add_arguments(self, parser):
        parser.add_argument("--host", default="0.0.0.0")
        parser.add_argument("--port", type=int, default=8000)

    def handle(self, *args, host, port, **options):
        backup_before_migrate()
        call_command("migrate", interactive=False, verbosity=1)
        connections.close_all()
        # The proxy in front (docker-proxy, then nginx) connects from an address that is not
        # 127.0.0.1, so without "*" uvicorn ignores X-Forwarded-Proto and the scheme stays
        # http: the MCP SDK builds URLs from it, e.g. OAuth metadata. Safe only because the
        # port is published on 127.0.0.1 alone (compose.yaml).
        uvicorn.run(
            "config.asgi:application",
            host=host,
            port=port,
            proxy_headers=True,
            forwarded_allow_ips="*",
        )
