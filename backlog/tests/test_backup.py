import os
import sqlite3
from datetime import date
from io import StringIO
from unittest import mock

import pytest
from django.conf import settings as django_settings
from django.core.management import call_command
from django.core.management.base import CommandError

from backlog.management.commands import backup


@pytest.fixture
def use_db(monkeypatch):
    def use(path):
        monkeypatch.setitem(django_settings.DATABASES["default"], "NAME", str(path))

    return use


@pytest.fixture
def db_file(tmp_path, use_db):
    path = tmp_path / "data" / "db.sqlite3"
    path.parent.mkdir()
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("INSERT INTO t VALUES ('kept')")
    conn.commit()
    # Left open so the row may still sit in the -wal file, as it would under the app.
    use_db(path)
    yield path
    conn.close()


def read_rows(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT v FROM t").fetchall()
    finally:
        conn.close()


def run_backup(*args):
    out = StringIO()
    call_command("backup", *args, stdout=out)
    return out.getvalue().strip()


def test_backup_copies_the_database_into_backups_next_to_it(db_file):
    target = run_backup()
    expected = db_file.parent / "backups" / f"db-{date.today().isoformat()}.sqlite3"
    assert target == str(expected)
    assert read_rows(expected) == [("kept",)]


def test_backup_again_on_the_same_day_replaces_the_copy(db_file, tmp_path):
    run_backup("--dir", str(tmp_path / "b"))
    conn = sqlite3.connect(db_file)
    conn.execute("INSERT INTO t VALUES ('later')")
    conn.commit()
    conn.close()
    target = run_backup("--dir", str(tmp_path / "b"))
    assert read_rows(target) == [("kept",), ("later",)]
    assert [p.name for p in (tmp_path / "b").iterdir()] == [os.path.basename(target)]


def test_rotation_keeps_the_newest_and_ignores_other_files(db_file, tmp_path):
    directory = tmp_path / "b"
    directory.mkdir()
    for day in range(1, 5):
        old = directory / f"db-2020-01-0{day}.sqlite3"
        old.write_bytes(b"")
        os.utime(old, (day * 1000, day * 1000))
    (directory / "notes.txt").write_text("mine")
    (directory / "pre-migrate-abc.sqlite3").write_bytes(b"")
    run_backup("--dir", str(directory), "--keep", "2")
    names = sorted(p.name for p in directory.iterdir())
    assert names == sorted(
        [
            "db-2020-01-04.sqlite3",
            f"db-{date.today().isoformat()}.sqlite3",
            "notes.txt",
            "pre-migrate-abc.sqlite3",
        ]
    )


def test_stale_daily_temp_files_are_removed_but_not_others(db_file, tmp_path):
    directory = tmp_path / "b"
    directory.mkdir()
    (directory / ".tmp-db-2020-01-01.sqlite3").write_bytes(b"half")
    (directory / ".tmp-pre-migrate-abc.sqlite3").write_bytes(b"being written by serve")
    run_backup("--dir", str(directory))
    assert [p.name for p in directory.glob(".tmp-*")] == [".tmp-pre-migrate-abc.sqlite3"]


def test_a_missing_database_is_an_error_and_is_not_created(use_db, tmp_path):
    missing = tmp_path / "nope" / "db.sqlite3"
    use_db(missing)
    with pytest.raises(CommandError, match="not found"):
        run_backup()
    assert not missing.exists()


def test_in_memory_database_is_rejected():
    with pytest.raises(CommandError, match="not a plain file"):
        run_backup()


@pytest.mark.parametrize(("value", "seconds"), [("24h", 86400), ("30m", 1800), ("1d", 86400)])
def test_parse_interval(value, seconds):
    assert backup.parse_interval(value) == seconds


@pytest.mark.parametrize("value", ["", "h", "0h", "-1h", "soon"])
def test_parse_interval_rejects_bad_values(value):
    with pytest.raises(CommandError):
        backup.parse_interval(value)


class Stop(Exception):
    pass


def test_every_waits_for_the_database_then_backs_up(use_db, tmp_path):
    path = tmp_path / "db.sqlite3"
    use_db(path)
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 1:
            sqlite3.connect(path).execute("CREATE TABLE t (v TEXT)").connection.close()
        else:
            raise Stop

    with mock.patch.object(backup.time, "sleep", fake_sleep), pytest.raises(Stop):
        call_command("backup", "--every", "24h")
    assert sleeps == [backup.WAIT_FOR_DATABASE, 86400]
    assert list((tmp_path / "backups").glob("db-*.sqlite3"))


def test_every_keeps_running_after_a_failed_backup(db_file):
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise Stop

    with (
        mock.patch.object(backup, "write_backup", side_effect=OSError("disk full")),
        mock.patch.object(backup.time, "sleep", fake_sleep),
        pytest.raises(Stop),
    ):
        call_command("backup", "--every", "1h")
    assert sleeps == [600, 600]


def test_every_retries_a_failed_backup_no_later_than_the_interval(db_file):
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        raise Stop

    with (
        mock.patch.object(backup, "write_backup", side_effect=OSError("disk full")),
        mock.patch.object(backup.time, "sleep", fake_sleep),
        pytest.raises(Stop),
    ):
        call_command("backup", "--every", "5m")
    assert sleeps == [300]
