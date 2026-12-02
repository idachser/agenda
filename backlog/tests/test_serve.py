import sqlite3
from unittest import mock

import pytest
from django.conf import settings as django_settings
from django.core.management import call_command

from backlog.management.commands import serve


@pytest.fixture
def calls():
    """Run `serve` with migrate and uvicorn replaced, recording the order of calls."""
    order = []
    with (
        mock.patch.object(serve, "backup_before_migrate", lambda: order.append("backup")),
        mock.patch.object(
            serve, "call_command", lambda name, **kw: order.append((name, kw["interactive"]))
        ),
        mock.patch.object(serve.uvicorn, "run", lambda *a, **kw: order.append(("run", a, kw))),
    ):
        yield order


def test_serve_backs_up_migrates_then_runs_uvicorn(calls):
    call_command("serve")
    assert calls == [
        "backup",
        ("migrate", False),
        (
            "run",
            ("config.asgi:application",),
            {
                "host": "0.0.0.0",
                "port": 8000,
                "proxy_headers": True,
                "forwarded_allow_ips": "*",
            },
        ),
    ]


def test_serve_takes_host_and_port(calls):
    call_command("serve", "--host", "127.0.0.1", "--port", "9000")
    assert calls[-1][2]["host"] == "127.0.0.1"
    assert calls[-1][2]["port"] == 9000


@pytest.fixture
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "db.sqlite3"
    monkeypatch.setitem(django_settings.DATABASES["default"], "NAME", str(path))
    return path


def make_db(path):
    sqlite3.connect(path).execute("CREATE TABLE t (v TEXT)").connection.close()


def test_no_backup_without_a_database_file(db_file):
    with mock.patch.object(serve, "pending_migrations") as pending:
        serve.backup_before_migrate()
    pending.assert_not_called()
    assert not db_file.exists()


def test_no_backup_without_pending_migrations(db_file):
    make_db(db_file)
    with mock.patch.object(serve, "pending_migrations", return_value=[]):
        serve.backup_before_migrate()
    assert not (db_file.parent / "backups").exists()


def test_backup_once_per_migration_plan(db_file):
    make_db(db_file)
    backups = db_file.parent / "backups"
    with mock.patch.object(serve, "pending_migrations", return_value=["backlog.0009_x"]):
        serve.backup_before_migrate()
        (first,) = backups.glob("pre-migrate-*.sqlite3")
        mtime = first.stat().st_mtime_ns
        serve.backup_before_migrate()
    assert list(backups.glob("pre-migrate-*.sqlite3")) == [first]
    assert first.stat().st_mtime_ns == mtime
    with mock.patch.object(serve, "pending_migrations", return_value=["backlog.0010_y"]):
        serve.backup_before_migrate()
    assert len(list(backups.glob("pre-migrate-*.sqlite3"))) == 2


@pytest.mark.django_db
def test_pending_migrations_is_empty_on_a_migrated_database():
    assert serve.pending_migrations() == []
