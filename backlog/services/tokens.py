"""API token services."""

import hashlib
import logging
import secrets
from datetime import timedelta

from django.db import OperationalError
from django.db.models import Q
from django.utils import timezone

from backlog.models import ApiToken
from backlog.services.base import InvalidInput, mutation
from backlog.services.validation import _text, _validate

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "agd_"
TOKEN_USAGE_RESOLUTION = timedelta(minutes=5)


def hash_token(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


@mutation
def create_api_token(name):
    """Create a token and return it with the raw value, which is not stored anywhere."""
    name = _text(name, "name", required=True)
    if ApiToken.objects.filter(name=name).exists():
        raise InvalidInput(f"A token named {name!r} already exists.")
    # 256 random bits: a plain SHA-256 is enough, a slow password hash would only add
    # latency to every MCP request.
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    token = ApiToken(name=name, token_hash=hash_token(raw))
    # The name was checked above; a random hash does not collide.
    _validate(token, validate_unique=False)
    token.save()
    return token, raw


def authenticate_token(raw):
    """Return the ApiToken for a raw bearer token, or None."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    # The SDK cuts exactly "Bearer " off the header, so extra spaces reach us.
    raw = raw.strip()
    token = ApiToken.objects.filter(token_hash=hash_token(raw)).first()
    if token is None:
        return None
    now = timezone.now()
    try:
        ApiToken.objects.filter(pk=token.pk).filter(
            Q(last_used_at__isnull=True) | Q(last_used_at__lt=now - TOKEN_USAGE_RESOLUTION)
        ).update(last_used_at=now)
    except OperationalError:
        # A busy database must not turn a valid token into a 401.
        logger.warning("Could not record use of API token %r", token.name, exc_info=True)
    return token
