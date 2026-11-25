import importlib

import config.settings


def test_sqlite_defaults_to_immediate_transactions():
    options = config.settings.DATABASES["default"]["OPTIONS"]
    assert (options["transaction_mode"], options["timeout"]) == ("IMMEDIATE", 20)


def test_database_url_options_override_sqlite_defaults(monkeypatch):
    monkeypatch.setenv("AGENDA_DATABASE_URL", "sqlite:////tmp/agenda-test.db?timeout=60")
    try:
        options = importlib.reload(config.settings).DATABASES["default"]["OPTIONS"]
    finally:
        monkeypatch.undo()
        importlib.reload(config.settings)
    assert options["timeout"] == 60
    assert options["transaction_mode"] == "IMMEDIATE"
