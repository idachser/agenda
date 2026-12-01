import os

# Every AGENDA_ variable from the developer's shell is dropped, then only test values are
# set; the empty AGENDA_ENV_FILE keeps settings from reading the developer's .env.
for name in [name for name in os.environ if name.startswith("AGENDA_")]:
    del os.environ[name]
os.environ.update(
    {
        "AGENDA_ENV_FILE": "",
        "AGENDA_SECRET_KEY": "test-secret-key",
        "AGENDA_ALLOWED_HOSTS": "testserver,localhost",
        "AGENDA_DATABASE_URL": "sqlite://:memory:",
    }
)

from config.settings import *  # noqa: E402, F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
