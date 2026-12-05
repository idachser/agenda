"""Input validation helpers shared by the services."""

from django.core.exceptions import ValidationError

from backlog.models import Priority
from backlog.services.base import InvalidInput

MAX_LIMIT = 100


def _text(value, field, *, required):
    if not isinstance(value, str):
        raise InvalidInput(f"{field} must be a string.")
    value = value.strip()
    if required and not value:
        raise InvalidInput(f"{field} must not be empty.")
    return value


def _choice(value, choices, field):
    if isinstance(value, str):
        value = value.strip()
    if not isinstance(value, str) or value not in choices.values:
        raise InvalidInput(f"Invalid {field} {value!r}. Allowed: {', '.join(choices.values)}.")
    return choices(value).value


def _priority(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value not in Priority.values:
        raise InvalidInput(
            f"Invalid priority {value!r}. Allowed: 1 (high), 2 (medium), 3 (low) or null."
        )
    return value


def _bool(value, field):
    if not isinstance(value, bool):
        raise InvalidInput(f"{field} must be true or false, got {value!r}.")
    return value


def _limit(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_LIMIT:
        raise InvalidInput(f"limit must be an integer from 1 to {MAX_LIMIT}, got {value!r}.")
    return value


def _validate(obj, exclude=None, validate_unique=True):
    try:
        obj.full_clean(exclude=exclude, validate_unique=validate_unique)
    except ValidationError as exc:
        if hasattr(exc, "error_dict"):
            message = "; ".join(
                f"{field}: {' '.join(messages)}" for field, messages in exc.message_dict.items()
            )
        else:
            message = " ".join(exc.messages)
        raise InvalidInput(message) from exc
