import logging
import os
import sqlite3
import time
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

logger = logging.getLogger(__name__)

DAILY_PREFIX = "db-"
TEMP_PREFIX = ".tmp-"
WAIT_FOR_DATABASE = 60
RETRY_AFTER_FAILURE = 600


def database_path() -> Path:
    database = settings.DATABASES["default"]
    if database["ENGINE"] != "django.db.backends.sqlite3":
        raise CommandError("backup supports only SQLite databases.")
    name = str(database["NAME"])
    if name == ":memory:" or name.startswith("file:"):
        raise CommandError(f"Cannot back up the database {name!r}: it is not a plain file.")
    return Path(name)


def write_backup(source: Path, target: Path) -> None:
    """Copy source to target with SQLite's online backup, replacing target atomically.

    The source opens read-only so a wrong path fails instead of creating an empty database;
    a copy with cp could miss writes still in the -wal file.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(TEMP_PREFIX + target.name)
    src = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
    try:
        temp.unlink(missing_ok=True)
        dst = sqlite3.connect(temp)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    os.replace(temp, target)


def rotate(directory: Path, prefix: str, keep: int) -> None:
    # Only files with the given prefix are touched, so anything else in the directory
    # survives; age is by mtime because pre-migrate names carry a hash, not a date.
    backups = sorted(directory.glob(f"{prefix}*.sqlite3"), key=lambda p: p.stat().st_mtime)
    for old in backups[: max(len(backups) - keep, 0)]:
        old.unlink()


def remove_stale_temp_files(directory: Path, prefix: str) -> None:
    # Only the caller's own prefix: serve writes pre-migrate copies into the same directory
    # while the backup container starts, and must not lose its file mid-write.
    for temp in directory.glob(f"{TEMP_PREFIX}{prefix}*"):
        temp.unlink(missing_ok=True)


def parse_interval(value: str) -> int:
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    value = value.strip().lower()
    try:
        seconds = int(value[:-1]) * units[value[-1]] if value[-1:] in units else int(value)
    except (ValueError, KeyError) as exc:
        raise CommandError(f"Invalid interval {value!r}; use e.g. 30m, 24h or 1d.") from exc
    if seconds <= 0:
        raise CommandError("The interval must be positive.")
    return seconds


class Command(BaseCommand):
    help = (
        "Back up the SQLite database to <dir>/db-YYYY-MM-DD.sqlite3 and keep the newest "
        "--keep daily copies. With --every, repeat forever (for the backup container)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dir", dest="directory", help="Backup directory; default: backups/ next to the db."
        )
        parser.add_argument("--keep", type=int, default=14, help="Daily copies to keep.")
        parser.add_argument("--every", help="Repeat at this interval, e.g. 24h.")

    def handle(self, *args, directory, keep, every, **options):
        source = database_path()
        directory = Path(directory) if directory else source.parent / "backups"
        if keep < 1:
            raise CommandError("--keep must be at least 1.")
        if every is None:
            if not source.exists():
                raise CommandError(f"Database file not found: {source}")
            self.stdout.write(str(self.run_once(source, directory, keep)))
            return
        self.run_forever(source, directory, keep, parse_interval(every))

    def run_once(self, source: Path, directory: Path, keep: int) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        remove_stale_temp_files(directory, DAILY_PREFIX)
        target = directory / f"{DAILY_PREFIX}{date.today().isoformat()}.sqlite3"
        write_backup(source, target)
        rotate(directory, DAILY_PREFIX, keep)
        logger.info("Backed up %s to %s", source, target)
        return target

    def run_forever(self, source: Path, directory: Path, keep: int, interval: int) -> None:
        while True:
            # The backup container starts with the app, before migrate has created the
            # database; waiting a full interval would skip the first day's backup.
            if not source.exists():
                logger.info("Database %s does not exist yet; checking again shortly", source)
                time.sleep(WAIT_FOR_DATABASE)
                continue
            try:
                self.run_once(source, directory, keep)
            except Exception:
                logger.exception("Backup failed; retrying in %d seconds", RETRY_AFTER_FAILURE)
                time.sleep(min(RETRY_AFTER_FAILURE, interval))
                continue
            time.sleep(interval)
