import importlib.util
import os
import re
from unittest import mock

import pytest
from django.core.exceptions import ImproperlyConfigured

import config.settings

SETTINGS_PATH = config.settings.__file__
BASE_ENV = {
    "AGENDA_SECRET_KEY": "test-secret-key",
    "AGENDA_DATABASE_URL": "sqlite://:memory:",
}


def load_settings(**env):
    """Execute settings.py as a fresh module under exactly the given AGENDA_ variables.

    importlib.reload would keep attributes a new run doesn't assign and leave the module
    half-initialised after an exception; read_env writes to os.environ behind monkeypatch.
    """
    environment = {k: v for k, v in os.environ.items() if not k.startswith("AGENDA_")}
    environment.update({**BASE_ENV, **env})
    environment = {k: v for k, v in environment.items() if v is not None}
    with mock.patch.dict(os.environ, environment, clear=True):
        spec = importlib.util.spec_from_file_location("agenda_settings_probe", SETTINGS_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def test_sqlite_defaults_to_immediate_transactions():
    options = load_settings().DATABASES["default"]["OPTIONS"]
    assert (options["transaction_mode"], options["timeout"]) == ("IMMEDIATE", 20)


def test_database_url_options_override_sqlite_defaults():
    settings = load_settings(AGENDA_DATABASE_URL="sqlite:////tmp/agenda-test.db?timeout=60")
    options = settings.DATABASES["default"]["OPTIONS"]
    assert options["timeout"] == 60
    assert options["transaction_mode"] == "IMMEDIATE"


def test_sqlite_uses_wal_unless_the_url_overrides_it():
    options = load_settings().DATABASES["default"]["OPTIONS"]
    assert "journal_mode=WAL" in options["init_command"]
    settings = load_settings(
        AGENDA_DATABASE_URL="sqlite:////tmp/agenda-test.db?init_command=PRAGMA+foreign_keys%3DON"
    )
    assert settings.DATABASES["default"]["OPTIONS"]["init_command"] == "PRAGMA foreign_keys=ON"


@pytest.mark.parametrize(
    ("env", "serve_static"),
    [
        ({"AGENDA_DEBUG": "True"}, True),
        ({"AGENDA_DEBUG": "False"}, False),
        ({"AGENDA_DEBUG": "False", "AGENDA_SERVE_STATIC": "True"}, True),
        ({"AGENDA_DEBUG": "True", "AGENDA_SERVE_STATIC": "False"}, False),
    ],
)
def test_serve_static_follows_debug_by_default(env, serve_static):
    assert load_settings(**env).SERVE_STATIC is serve_static


@pytest.mark.parametrize("database_url", [None, "", "  "])
def test_production_requires_a_database_url(database_url):
    with pytest.raises(ImproperlyConfigured, match="AGENDA_DATABASE_URL"):
        load_settings(AGENDA_DEBUG="False", AGENDA_DATABASE_URL=database_url)


def test_debug_defaults_to_sqlite_in_the_checkout():
    settings = load_settings(AGENDA_DEBUG="True", AGENDA_DATABASE_URL=None)
    database = settings.DATABASES["default"]
    assert database["NAME"] == settings.BASE_DIR / "db.sqlite3"
    assert database["OPTIONS"]["transaction_mode"] == "IMMEDIATE"


@pytest.mark.parametrize("secret_key", [None, "", "   "])
def test_secret_key_is_required(secret_key):
    with pytest.raises(ImproperlyConfigured, match="AGENDA_SECRET_KEY"):
        load_settings(AGENDA_SECRET_KEY=secret_key)


def test_env_file_must_exist(tmp_path):
    for path in (tmp_path / "missing.env", tmp_path):
        with pytest.raises(ImproperlyConfigured, match=re.escape(str(path))):
            load_settings(AGENDA_ENV_FILE=str(path))


def test_env_file_is_read_but_does_not_override_the_environment(tmp_path):
    env_file = tmp_path / "agenda.env"
    env_file.write_text("AGENDA_TIME_ZONE=Asia/Tokyo\nAGENDA_LANGUAGE_CODE=de\n")
    settings = load_settings(AGENDA_ENV_FILE=str(env_file), AGENDA_LANGUAGE_CODE="ru")
    assert settings.TIME_ZONE == "Asia/Tokyo"
    assert settings.LANGUAGE_CODE == "ru"
    assert "AGENDA_TIME_ZONE" not in os.environ


def test_forwarded_proto_is_trusted_only_when_enabled():
    assert not hasattr(load_settings(), "SECURE_PROXY_SSL_HEADER")
    settings = load_settings(AGENDA_USE_X_FORWARDED_PROTO="True")
    assert settings.SECURE_PROXY_SSL_HEADER == ("HTTP_X_FORWARDED_PROTO", "https")
