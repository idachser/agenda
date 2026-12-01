from datetime import timedelta
from io import StringIO
from unittest import mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import OperationalError
from django.db.models import QuerySet
from django.utils import timezone

from backlog import services
from backlog.models import ApiToken
from backlog.services import InvalidInput

pytestmark = pytest.mark.django_db


def test_create_api_token_stores_only_the_hash():
    token, raw = services.create_api_token("  laptop ")
    assert token.name == "laptop"
    assert raw.startswith("agd_")
    assert len(raw) > 40
    stored = ApiToken.objects.get()
    assert stored.token_hash != raw
    assert raw not in stored.token_hash
    assert len(stored.token_hash) == 64


def test_tokens_are_unique():
    _, first = services.create_api_token("a")
    _, second = services.create_api_token("b")
    assert first != second


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_create_api_token_rejects_bad_names(name):
    with pytest.raises(InvalidInput):
        services.create_api_token(name)


def test_create_api_token_rejects_taken_name():
    services.create_api_token("laptop")
    with pytest.raises(InvalidInput, match="already exists"):
        services.create_api_token("laptop")


def test_authenticate_token():
    token, raw = services.create_api_token("laptop")
    assert services.authenticate_token(raw) == token
    assert services.authenticate_token(f"  {raw} ") == token
    assert services.authenticate_token(raw + "x") is None
    assert services.authenticate_token("") is None
    assert services.authenticate_token("   ") is None
    assert services.authenticate_token(None) is None


def test_deleted_token_no_longer_authenticates():
    token, raw = services.create_api_token("laptop")
    token.delete()
    assert services.authenticate_token(raw) is None


def test_last_used_at_is_throttled():
    token, raw = services.create_api_token("laptop")
    start = timezone.now()
    with mock.patch("django.utils.timezone.now", return_value=start):
        services.authenticate_token(raw)
    token.refresh_from_db()
    assert token.last_used_at == start

    with mock.patch("django.utils.timezone.now", return_value=start + timedelta(minutes=4)):
        services.authenticate_token(raw)
    token.refresh_from_db()
    assert token.last_used_at == start

    later = start + timedelta(minutes=6)
    with mock.patch("django.utils.timezone.now", return_value=later):
        services.authenticate_token(raw)
    token.refresh_from_db()
    assert token.last_used_at == later


def test_failed_usage_write_still_authenticates():
    token, raw = services.create_api_token("laptop")
    with mock.patch.object(QuerySet, "update", side_effect=OperationalError("database is locked")):
        assert services.authenticate_token(raw) == token


def test_create_token_command_prints_the_token():
    out, err = StringIO(), StringIO()
    call_command("create_token", "laptop", stdout=out, stderr=err)
    raw = out.getvalue().strip()
    assert services.authenticate_token(raw).name == "laptop"
    assert "claude mcp add --transport http --scope user agenda" in err.getvalue()


def test_create_token_command_rejects_taken_name():
    services.create_api_token("laptop")
    with pytest.raises(CommandError, match="already exists"):
        call_command("create_token", "laptop", stdout=StringIO(), stderr=StringIO())
