import json
from unittest import mock

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import OperationalError
from mcp.types import LATEST_PROTOCOL_VERSION
from starlette.testclient import TestClient

from backlog import services
from backlog.models import ApiToken
from config.asgi import build_application

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": LATEST_PROTOCOL_VERSION,
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.fixture
def token():
    return services.create_api_token("test")[1]


@pytest.fixture
def client():
    # The context manager runs the lifespan, which starts the MCP session manager.
    with TestClient(build_application()) as client:
        yield client


def initialize(client, path="/mcp", token=None, **headers):
    if token is not None:
        headers.setdefault("Authorization", f"Bearer {token}")
    return client.post(path, json=INITIALIZE, headers={**MCP_HEADERS, **headers})


def test_other_paths_go_to_django(client):
    response = client.get("/admin/login/")
    assert response.status_code == 200
    assert "csrfmiddlewaretoken" in response.text


def test_mcp_initialize(client, token):
    response = initialize(client, token=token)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["result"]["serverInfo"]["name"] == "agenda"


def test_mcp_requires_a_token(client):
    response = initialize(client)
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer ")


@pytest.mark.parametrize("authorization", ["Bearer agd_wrong", "Bearer", "Basic dXNlcjpwYXNz"])
def test_mcp_rejects_invalid_credentials(client, token, authorization):
    assert initialize(client, Authorization=authorization).status_code == 401


def test_mcp_tolerates_extra_spaces_around_the_token(client, token):
    assert initialize(client, Authorization=f"Bearer   {token}").status_code == 200


def test_mcp_calls_a_tool_with_a_token(client, token):
    request = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "list_projects", "arguments": {}},
    }
    headers = {
        **MCP_HEADERS,
        "Authorization": f"Bearer {token}",
        # The newest protocol wants a _meta envelope on every stateless call; the older
        # version keeps this request minimal.
        "MCP-Protocol-Version": "2025-06-18",
    }
    response = client.post("/mcp", json=request, headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert not result.get("isError")
    projects = json.loads(result["content"][0]["text"])["projects"]
    assert [project["slug"] for project in projects] == ["inbox"]


def test_database_error_during_token_check_is_a_500(token):
    with (
        mock.patch.object(
            services, "authenticate_token", side_effect=OperationalError("database is locked")
        ),
        TestClient(build_application(), raise_server_exceptions=False) as client,
    ):
        # A 401 would make the client discard a token that is still valid.
        assert initialize(client, token=token).status_code == 500


def test_mcp_rejects_get_without_token(client):
    assert client.get("/mcp", headers=MCP_HEADERS).status_code == 401


def test_mcp_accepts_lowercase_scheme(client, token):
    assert initialize(client, Authorization=f"bearer {token}").status_code == 200


def test_mcp_rejects_deleted_token(client, token):
    ApiToken.objects.all().delete()
    assert initialize(client, token=token).status_code == 401


def test_mcp_accepts_trailing_slash(client, token):
    response = initialize(client, "/mcp/", token=token)
    assert response.json()["result"]["serverInfo"]["name"] == "agenda"


def test_mcp_allows_localhost_when_debug_hosts_are_empty(settings, token):
    settings.DEBUG = True
    settings.ALLOWED_HOSTS = []
    with TestClient(build_application(), base_url="http://localhost:8000") as client:
        assert initialize(client, token=token).status_code == 200


@pytest.mark.parametrize("host", ["localhost", "localhost:8000"])
def test_mcp_accepts_allowed_host(client, token, host):
    assert initialize(client, token=token, Host=host).status_code == 200


def test_mcp_rejects_unknown_host(client, token):
    assert initialize(client, token=token, Host="evil.example").status_code == 421


def test_mcp_checks_the_token_before_the_host(client):
    assert initialize(client, Host="evil.example").status_code == 401


def test_mcp_rejects_unknown_origin(client, token):
    response = initialize(client, token=token, Origin="https://evil.example")
    assert response.status_code == 403


def test_mcp_accepts_allowed_origin(client, token):
    response = initialize(client, token=token, Origin="http://localhost:6274")
    assert response.status_code == 200


@pytest.mark.parametrize("host", ["*", ".example.com"])
def test_wildcard_allowed_host_is_rejected(settings, host):
    settings.ALLOWED_HOSTS = ["localhost", host]
    with pytest.raises(ImproperlyConfigured):
        build_application()


def test_static_files_are_served_only_when_enabled(settings):
    path = "/static/vendor/htmx-2.0.4.min.js"
    settings.DEBUG = False
    settings.SERVE_STATIC = True
    with TestClient(build_application()) as client:
        response = client.get(path)
    assert response.status_code == 200
    assert "htmx" in response.text[:100]
    settings.SERVE_STATIC = False
    with TestClient(build_application()) as client:
        assert client.get(path).status_code == 404
