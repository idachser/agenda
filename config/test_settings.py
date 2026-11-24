import os

# Assigned, not setdefault: values from the developer's shell or env file must not leak
# into tests. AGENDA_ENV_FILE is dropped so settings never read the real env file.
os.environ.pop("AGENDA_ENV_FILE", None)
os.environ.update(
    {
        "SECRET_KEY": "test-secret-key",
        "DEBUG": "False",
        "ALLOWED_HOSTS": "testserver,localhost",
        "DATABASE_URL": "sqlite://:memory:",
    }
)

from config.settings import *  # noqa: E402, F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
