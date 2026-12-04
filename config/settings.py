import os
from pathlib import Path
from urllib.parse import urlsplit

import environ
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# All app variables share the AGENDA_ prefix so test_settings can strip every one of them
# without keeping a list in sync.
ENV_PREFIX = "AGENDA_"
env = environ.Env()
env.prefix = ENV_PREFIX

# An empty AGENDA_ENV_FILE reads no file at all, so the tests never pick up the developer's
# .env. Not env.str: with default=None, django-environ turns "" into None as well.
env_file = os.environ.get(f"{ENV_PREFIX}ENV_FILE")
if env_file is None:
    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        env_path = None
elif env_file.strip():
    env_path = Path(env_file).expanduser()
    if not env_path.exists():
        raise ImproperlyConfigured(f"{ENV_PREFIX}ENV_FILE points to a missing file: {env_path}")
else:
    env_path = None

if env_path is not None:
    # read_env swallows a missing or unreadable file with an INFO log nobody sees.
    if not env_path.is_file() or not os.access(env_path, os.R_OK):
        raise ImproperlyConfigured(f"Env file is not a readable file: {env_path}")
    # Variables already in the environment win over the file.
    environ.Env.read_env(env_path)

SECRET_KEY = env.str("SECRET_KEY", default="").strip()
if not SECRET_KEY:
    where = f" (e.g. in {env_path})" if env_path else ""
    raise ImproperlyConfigured(f"Set {ENV_PREFIX}SECRET_KEY to a non-empty value{where}")
DEBUG = env.bool("DEBUG", default=False)
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# The public address of the server install, e.g. https://agenda.example.com. Setting it turns
# on OAuth for the claude.ai connector: Claude receives URLs built from it, and the token
# resource is PUBLIC_URL + "/mcp", which must equal the URL entered in Claude exactly.
PUBLIC_URL = env.str("PUBLIC_URL", default="").strip().rstrip("/")
if PUBLIC_URL:
    _public = urlsplit(PUBLIC_URL)
    if _public.scheme not in ("http", "https") or not _public.hostname:
        raise ImproperlyConfigured(f"{ENV_PREFIX}PUBLIC_URL must be like https://host")
    if _public.path or _public.query or _public.fragment:
        raise ImproperlyConfigured(f"{ENV_PREFIX}PUBLIC_URL must not have a path")
    # The SDK refuses an http issuer on any other host.
    if _public.scheme != "https" and not (DEBUG and _public.hostname in ("localhost", "127.0.0.1")):
        raise ImproperlyConfigured(
            f"{ENV_PREFIX}PUBLIC_URL must use https (http only for localhost in DEBUG)"
        )
    if _public.hostname not in [host.lower() for host in ALLOWED_HOSTS]:
        raise ImproperlyConfigured(
            f"The host of {ENV_PREFIX}PUBLIC_URL must be in {ENV_PREFIX}ALLOWED_HOSTS"
        )
    # Canonical form (lowercase host, no default port): the issuer and the resource are
    # compared with what Claude derives from the URL entered there.
    _default_port = 80 if _public.scheme == "http" else 443
    _port = "" if _public.port in (None, _default_port) else f":{_public.port}"
    PUBLIC_URL = f"{_public.scheme}://{_public.hostname}{_port}"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "backlog",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "backlog.context_processors.key_pattern",
            ],
        },
    },
]

# In production the database must live in a data directory outside the code checkout,
# so the in-repo SQLite default is only offered in DEBUG.
if database_url := env.str("DATABASE_URL", default="").strip():
    DATABASES = {"default": env.db_url_config(database_url)}
elif DEBUG:
    DATABASES = {
        "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}
    }
else:
    raise ImproperlyConfigured(f"Set {ENV_PREFIX}DATABASE_URL to a non-empty value")

# Admin and MCP write concurrently. A DEFERRED transaction that has already read fails
# with "database is locked" as soon as another writer holds the lock; IMMEDIATE takes
# the write lock up front, so it waits up to `timeout` seconds instead.
if DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3":
    DATABASES["default"]["OPTIONS"] = {
        "transaction_mode": "IMMEDIATE",
        "timeout": 20,
        "init_command": "PRAGMA journal_mode=WAL;",
        **DATABASES["default"].get("OPTIONS", {}),
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = env.str("LANGUAGE_CODE", default="en-us")
TIME_ZONE = env.str("TIME_ZONE", default="Europe/Berlin")
USE_I18N = True
USE_TZ = True

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "board"
LOGOUT_REDIRECT_URL = "login"

STATIC_URL = "static/"
STATIC_ROOT = env.path("STATIC_ROOT", default=BASE_DIR / "staticfiles")
STATICFILES_DIRS = [BASE_DIR / "static"]
# compose.yaml turns this on in both install modes.
SERVE_STATIC = env.bool("SERVE_STATIC", default=DEBUG)

# Django's default console handler only runs with DEBUG=True and errors otherwise go to
# mail_admins, so without this a 500 traceback in production is lost. One handler on root
# covers django.request, backlog and the MCP SDK; the empty handler list on "django" drops
# the defaults so nothing is printed twice. uvicorn configures its loggers before Django
# loads, hence disable_existing_loggers=False.
LOG_LEVEL = env.str("LOG_LEVEL", default="INFO").strip().upper()
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"stderr": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["stderr"], "level": LOG_LEVEL},
    "loggers": {"django": {"handlers": [], "level": LOG_LEVEL, "propagate": True}},
}

MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.console.EmailBackend",
    },
}

SILENCED_SYSTEM_CHECKS = [
    # The app sends no email (no password reset, ADMINS is empty), so check --deploy's
    # demand for a production mail backend does not apply. Add one before sending any.
    "mail.E001",
    # Preload needs includeSubDomains on the registrable domain, which an app on a
    # subdomain cannot set, and the preload list is close to irreversible.
    "security.W021",
]

# Security flags are explicit rather than derived from DEBUG: DEBUG=False does not imply
# the app sits behind the HTTPS-terminating nginx, and trusting X-Forwarded-Proto
# without that proxy would be unsafe.
if env.bool("USE_X_FORWARDED_PROTO", default=False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=False)
SESSION_COOKIE_SECURE = env.bool("SESSION_COOKIE_SECURE", default=False)
CSRF_COOKIE_SECURE = env.bool("CSRF_COOKIE_SECURE", default=False)
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", default=False)
