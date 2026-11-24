import os

# Every AGENDA_ variable from the developer's shell is dropped (including AGENDA_ENV_FILE,
# so the real env file is never read), then only test values are set.
for name in [name for name in os.environ if name.startswith("AGENDA_")]:
    del os.environ[name]
os.environ.update(
    {
        "AGENDA_SECRET_KEY": "test-secret-key",
        "AGENDA_ALLOWED_HOSTS": "testserver,localhost",
        "AGENDA_DATABASE_URL": "sqlite://:memory:",
    }
)

from config.settings import *  # noqa: E402, F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
