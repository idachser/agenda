import pytest
from django.core.exceptions import ImproperlyConfigured
from mcp.types import LATEST_PROTOCOL_VERSION
from starlette.testclient import TestClient

from config.asgi import build_application

pytestmark = pytest.mark.django_db(transaction=True)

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
def debug(settings):
    settings.DEBUG = True


@pytest.fixture
def client():
    # The context manager runs the lifespan, which starts the MCP session manager.
    with TestClient(build_application()) as client:
        yield client


def initialize(client, path="/mcp", **headers):
    return client.post(path, json=INITIALIZE, headers={**MCP_HEADERS, **headers})


def test_other_paths_go_to_django(client):
    response = client.get("/admin/login/")
    assert response.status_code == 200
    assert "csrfmiddlewaretoken" in response.text


def test_mcp_initialize(debug, client):
    response = initialize(client)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["result"]["serverInfo"]["name"] == "agenda"


def test_mcp_accepts_trailing_slash(debug, client):
    assert initialize(client, "/mcp/").json()["result"]["serverInfo"]["name"] == "agenda"


def test_mcp_allows_localhost_when_debug_hosts_are_empty(debug, settings):
    settings.ALLOWED_HOSTS = []
    with TestClient(build_application(), base_url="http://localhost:8000") as client:
        assert initialize(client).status_code == 200


@pytest.mark.parametrize("host", ["localhost", "localhost:8000"])
def test_mcp_accepts_allowed_host(debug, client, host):
    assert initialize(client, Host=host).status_code == 200


def test_mcp_rejects_unknown_host(debug, client):
    assert initialize(client, Host="evil.example").status_code == 421


def test_mcp_rejects_unknown_origin(debug, client):
    assert initialize(client, Origin="https://evil.example").status_code == 403


def test_mcp_accepts_allowed_origin(debug, client):
    assert initialize(client, Origin="http://localhost:6274").status_code == 200


def test_mcp_is_locked_without_debug(client):
    assert initialize(client).status_code == 403


@pytest.mark.parametrize("host", ["*", ".example.com"])
def test_wildcard_allowed_host_is_rejected(settings, host):
    settings.ALLOWED_HOSTS = ["localhost", host]
    with pytest.raises(ImproperlyConfigured):
        build_application()
