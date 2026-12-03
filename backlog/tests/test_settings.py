import importlib.util
import os
import re
import shutil
from unittest import mock

import pytest
from django.conf import settings as django_settings
from django.core.exceptions import ImproperlyConfigured

import config.settings

SETTINGS_PATH = config.settings.__file__
BASE_ENV = {
    "AGENDA_ENV_FILE": "",
    "AGENDA_SECRET_KEY": "test-secret-key",
    "AGENDA_DATABASE_URL": "sqlite://:memory:",
}


def load_settings(settings_path=SETTINGS_PATH, **env):
    """Execute settings.py as a fresh module under exactly the given AGENDA_ variables.

    importlib.reload would keep attributes a new run doesn't assign and leave the module
    half-initialised after an exception; read_env writes to os.environ behind monkeypatch.
    """
    environment = {k: v for k, v in os.environ.items() if not k.startswith("AGENDA_")}
    environment.update({**BASE_ENV, **env})
    environment = {k: v for k, v in environment.items() if v is not None}
    with mock.patch.dict(os.environ, environment, clear=True):
        spec = importlib.util.spec_from_file_location("agenda_settings_probe", settings_path)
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


@pytest.fixture
def checkout(tmp_path):
    """A copy of settings.py in a fake checkout, so BASE_DIR / ".env" is under tmp_path."""
    (tmp_path / "config").mkdir()
    shutil.copy(SETTINGS_PATH, tmp_path / "config" / "settings.py")
    return tmp_path


def test_env_file_defaults_to_the_checkout(checkout):
    (checkout / ".env").write_text("AGENDA_TIME_ZONE=Asia/Tokyo\n")
    settings_path = checkout / "config" / "settings.py"
    assert load_settings(settings_path, AGENDA_ENV_FILE=None).TIME_ZONE == "Asia/Tokyo"
    assert load_settings(settings_path, AGENDA_ENV_FILE="").TIME_ZONE == "Europe/Berlin"
    assert load_settings(settings_path, AGENDA_ENV_FILE="  ").TIME_ZONE == "Europe/Berlin"


def test_missing_checkout_env_file_is_fine(checkout):
    settings = load_settings(checkout / "config" / "settings.py", AGENDA_ENV_FILE=None)
    assert settings.SECRET_KEY == "test-secret-key"


def test_missing_secret_key_names_the_env_file_that_was_read(checkout):
    (checkout / ".env").write_text("AGENDA_TIME_ZONE=Asia/Tokyo\n")
    with pytest.raises(ImproperlyConfigured, match=re.escape(str(checkout / ".env"))):
        load_settings(
            checkout / "config" / "settings.py", AGENDA_ENV_FILE=None, AGENDA_SECRET_KEY=None
        )


def test_explicit_env_file_replaces_the_checkout_one(checkout):
    (checkout / ".env").write_text("AGENDA_TIME_ZONE=Asia/Tokyo\nAGENDA_LANGUAGE_CODE=de\n")
    other = checkout / "other.env"
    other.write_text("AGENDA_TIME_ZONE=America/Lima\n")
    settings = load_settings(checkout / "config" / "settings.py", AGENDA_ENV_FILE=str(other))
    assert settings.TIME_ZONE == "America/Lima"
    assert settings.LANGUAGE_CODE == "en-us"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_unreadable_env_file_is_an_error(checkout):
    env_file = checkout / ".env"
    env_file.write_text("AGENDA_TIME_ZONE=Asia/Tokyo\n")
    env_file.chmod(0)
    with pytest.raises(ImproperlyConfigured, match="not a readable file"):
        load_settings(checkout / "config" / "settings.py", AGENDA_ENV_FILE=None)


def test_checkout_env_directory_is_an_error(checkout):
    (checkout / ".env").mkdir()
    with pytest.raises(ImproperlyConfigured, match="not a readable file"):
        load_settings(checkout / "config" / "settings.py", AGENDA_ENV_FILE=None)


def test_the_suite_does_not_read_the_developers_env_file():
    assert django_settings.SECRET_KEY == "test-secret-key"
    assert django_settings.DEBUG is False


def test_forwarded_proto_is_trusted_only_when_enabled():
    assert not hasattr(load_settings(), "SECURE_PROXY_SSL_HEADER")
    settings = load_settings(AGENDA_USE_X_FORWARDED_PROTO="True")
    assert settings.SECURE_PROXY_SSL_HEADER == ("HTTP_X_FORWARDED_PROTO", "https")


def test_log_level_defaults_to_info_and_reads_the_env():
    assert load_settings().LOGGING["root"]["level"] == "INFO"
    settings = load_settings(AGENDA_LOG_LEVEL=" warning ")
    assert settings.LOGGING["root"]["level"] == "WARNING"
    assert settings.LOGGING["loggers"]["django"]["level"] == "WARNING"


def test_hsts_include_subdomains_reads_the_env():
    assert load_settings().SECURE_HSTS_INCLUDE_SUBDOMAINS is False
    settings = load_settings(AGENDA_SECURE_HSTS_INCLUDE_SUBDOMAINS="True")
    assert settings.SECURE_HSTS_INCLUDE_SUBDOMAINS is True


# JSONField's system check asks the database whether it supports JSON.
@pytest.mark.django_db
def test_deploy_check_passes_with_the_server_settings(settings):
    from django.core.management import call_command
    from django.core.management.utils import get_random_secret_key

    settings.SECRET_KEY = get_random_secret_key()
    settings.SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    settings.SECURE_SSL_REDIRECT = True
    settings.SESSION_COOKIE_SECURE = True
    settings.CSRF_COOKIE_SECURE = True
    settings.SECURE_HSTS_SECONDS = 300
    settings.SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    call_command("check", "--deploy", "--fail-level", "WARNING")


def test_public_url_is_off_by_default():
    assert load_settings().PUBLIC_URL == ""


def test_public_url_drops_a_trailing_slash():
    settings = load_settings(
        AGENDA_PUBLIC_URL="https://agenda.example.com/", AGENDA_ALLOWED_HOSTS="agenda.example.com"
    )
    assert settings.PUBLIC_URL == "https://agenda.example.com"


@pytest.mark.parametrize(
    ("value", "env", "message"),
    [
        ("agenda.example.com", {}, "like https://host"),
        ("https://agenda.example.com/agenda", {}, "must not have a path"),
        ("http://agenda.example.com", {}, "must use https"),
        ("http://agenda.example.com", {"AGENDA_DEBUG": "True"}, "must use https"),
        ("https://other.example.com", {}, "must be in AGENDA_ALLOWED_HOSTS"),
    ],
)
def test_public_url_is_checked(value, env, message):
    with pytest.raises(ImproperlyConfigured, match=message):
        load_settings(AGENDA_PUBLIC_URL=value, AGENDA_ALLOWED_HOSTS="agenda.example.com", **env)


@pytest.mark.parametrize("value", ["https://Agenda.Example.com", "HTTPS://agenda.example.com:443/"])
def test_public_url_is_canonical(value):
    settings = load_settings(AGENDA_PUBLIC_URL=value, AGENDA_ALLOWED_HOSTS="Agenda.example.com")
    assert settings.PUBLIC_URL == "https://agenda.example.com"


def test_public_url_keeps_another_port():
    settings = load_settings(
        AGENDA_PUBLIC_URL="https://agenda.example.com:8443",
        AGENDA_ALLOWED_HOSTS="agenda.example.com",
    )
    assert settings.PUBLIC_URL == "https://agenda.example.com:8443"


def test_public_url_may_use_http_in_debug():
    settings = load_settings(
        AGENDA_PUBLIC_URL="http://localhost:8765",
        AGENDA_DEBUG="True",
        AGENDA_ALLOWED_HOSTS="localhost",
    )
    assert settings.PUBLIC_URL == "http://localhost:8765"
