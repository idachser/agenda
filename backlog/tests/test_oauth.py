import base64
import hashlib
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.test import Client as DjangoClient
from django.utils import timezone
from starlette.testclient import TestClient

from backlog import services
from backlog.models import OAuthAuthorizationRequest, OAuthClient, OAuthCode, OAuthToken
from backlog.oauth import store
from backlog.tests.test_asgi import INITIALIZE, MCP_HEADERS
from config.asgi import build_application

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

PUBLIC_URL = "https://agenda.test"
RESOURCE = f"{PUBLIC_URL}/mcp"
CALLBACK = store.CLAUDE_REDIRECT_URI


@pytest.fixture
def oauth_settings(settings):
    settings.PUBLIC_URL = PUBLIC_URL
    settings.ALLOWED_HOSTS = ["agenda.test"]
    return settings


@pytest.fixture
def client(oauth_settings):
    with TestClient(build_application(), base_url=PUBLIC_URL) as client:
        yield client


@pytest.fixture
def user():
    return get_user_model().objects.create_user("me", password="pw")


@pytest.fixture
def browser(user, oauth_settings):
    browser = DjangoClient(HTTP_HOST="agenda.test")
    browser.force_login(user)
    return browser


def register(client, redirect_uris=(CALLBACK,), **metadata):
    return client.post(
        "/register",
        json={
            "client_name": "Claude",
            "redirect_uris": list(redirect_uris),
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "client_secret_post",
            **metadata,
        },
    )


def pkce():
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


def authorize(client, registered, challenge, **params):
    return client.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": registered["client_id"],
            "redirect_uri": CALLBACK,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "the-state",
            "resource": RESOURCE,
            **params,
        },
        follow_redirects=False,
    )


def query(url):
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def token_request(client, registered, **form):
    return client.post(
        "/token",
        data={
            "client_id": registered["client_id"],
            "client_secret": registered["client_secret"],
            **form,
        },
    )


@pytest.fixture
def registered(client):
    response = register(client)
    assert response.status_code == 201, response.text
    return response.json()


def consent_url(client, registered, challenge, **params):
    response = authorize(client, registered, challenge, **params)
    assert response.status_code == 302, response.text
    return response.headers["location"]


def approve(browser, url):
    response = browser.post(urlsplit(url).path, {"decision": "approve"}, secure=True)
    assert response.status_code == 302
    return query(response["Location"])


@pytest.fixture
def tokens(client, registered, browser):
    verifier, challenge = pkce()
    answer = approve(browser, consent_url(client, registered, challenge))
    response = token_request(
        client,
        registered,
        grant_type="authorization_code",
        code=answer["code"],
        redirect_uri=CALLBACK,
        code_verifier=verifier,
        resource=RESOURCE,
    )
    assert response.status_code == 200, response.text
    return response.json()


def call_mcp(client, token):
    return client.post(
        "/mcp", json=INITIALIZE, headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"}
    )


# --- metadata ---


def test_authorization_server_metadata(client):
    metadata = client.get("/.well-known/oauth-authorization-server").json()
    assert metadata["issuer"] == PUBLIC_URL
    assert metadata["authorization_endpoint"] == f"{PUBLIC_URL}/authorize"
    assert metadata["token_endpoint"] == f"{PUBLIC_URL}/token"
    assert metadata["registration_endpoint"] == f"{PUBLIC_URL}/register"
    assert metadata["code_challenge_methods_supported"] == ["S256"]
    assert "revocation_endpoint" not in metadata


def test_protected_resource_metadata(client):
    metadata = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert metadata["resource"] == RESOURCE
    assert metadata["authorization_servers"] == [PUBLIC_URL]


def test_mcp_without_a_token_points_to_the_metadata(client):
    response = client.post("/mcp", json=INITIALIZE, headers=MCP_HEADERS)
    assert response.status_code == 401
    assert (
        f'resource_metadata="{PUBLIC_URL}/.well-known/oauth-protected-resource/mcp"'
        in response.headers["www-authenticate"]
    )


def test_oauth_paths_are_off_without_a_public_url(settings):
    settings.PUBLIC_URL = ""
    with TestClient(build_application()) as client:
        assert client.get("/.well-known/oauth-authorization-server").status_code == 404
        assert client.post("/register", json={}).status_code == 404
        assert client.post("/token", data={}).status_code == 404


# --- registration ---


@pytest.mark.parametrize(
    "uri",
    [
        "http://chat.example.com/callback",
        "ftp://claude.ai/callback",
        "https://chat.example.com/callback#fragment",
    ],
)
def test_registration_rejects_unsafe_redirect_uris(client, uri):
    response = register(client, redirect_uris=[CALLBACK, uri])
    assert response.status_code == 400
    assert not OAuthClient.objects.exists()


@pytest.mark.parametrize(
    "uri",
    [
        "https://chatgpt.com/connector_platform_oauth_redirect",
        "https://chat.example.com/oauth/callback",
        "http://localhost:53682/callback",
        "http://127.0.0.1:41000/oauth/callback",
    ],
)
def test_registration_accepts_https_and_loopback_redirect_uris(client, uri):
    assert register(client, redirect_uris=[uri]).status_code == 201


@pytest.mark.parametrize(
    ("uri", "app"),
    [
        ("https://claude.ai/api/mcp/auth_callback", "Claude"),
        ("https://www.claude.com/cb", "Claude"),
        ("https://chatgpt.com/cb", "ChatGPT"),
        ("http://localhost:5000/cb", "local"),
        ("https://claude.ai.evil.example/cb", None),
        ("https://evilclaude.ai/cb", None),
        ("https://openai-login.example/cb", None),
    ],
)
def test_known_app_matches_whole_domains(uri, app):
    assert store.known_app(uri) == app


def consent_page(client, browser, redirect_uri):
    registered = register(client, redirect_uris=[redirect_uri]).json()
    url = consent_url(client, registered, pkce()[1], redirect_uri=redirect_uri)
    return browser.get(urlsplit(url).path, secure=True).content.decode()


def test_consent_page_warns_about_an_unknown_app(client, browser):
    page = consent_page(client, browser, "https://claude.ai.evil.example/cb")
    assert "does not know claude.ai.evil.example" in page


def test_consent_page_names_a_known_app_without_the_warning(client, browser):
    page = consent_page(client, browser, CALLBACK)
    assert "(Claude)" in page
    assert "does not know" not in page


def settle_clients():
    OAuthClient.objects.update(
        created_at=timezone.now() - store.OAUTH_CLIENT_SETTLING - timedelta(seconds=1)
    )


def add_settled_client(client_id):
    store.register_oauth_client(client_id, "", {}, [CALLBACK])
    settle_clients()


def test_registration_evicts_the_oldest_idle_clients(registered, monkeypatch):
    monkeypatch.setattr(store, "MAX_OAUTH_CLIENTS", 3)
    settle_clients()
    for number in range(4):
        add_settled_client(f"extra-{number}")
    ids = set(OAuthClient.objects.values_list("client_id", flat=True))
    assert ids == {"extra-1", "extra-2", "extra-3"}


def test_registration_keeps_clients_with_live_tokens(tokens, registered, monkeypatch):
    monkeypatch.setattr(store, "MAX_OAUTH_CLIENTS", 2)
    add_settled_client("extra-0")
    add_settled_client("extra-1")
    ids = set(OAuthClient.objects.values_list("client_id", flat=True))
    assert ids == {registered["client_id"], "extra-1"}


def test_registration_keeps_young_clients(registered, monkeypatch):
    monkeypatch.setattr(store, "MAX_OAUTH_CLIENTS", 1)
    with pytest.raises(services.Conflict):
        store.register_oauth_client("extra", "", {}, [CALLBACK])


def test_registration_keeps_clients_waiting_for_consent(client, registered, monkeypatch):
    consent_url(client, registered, pkce()[1])
    settle_clients()
    monkeypatch.setattr(store, "MAX_OAUTH_CLIENTS", 1)
    with pytest.raises(services.Conflict):
        store.register_oauth_client("extra", "", {}, [CALLBACK])


def test_registration_keeps_clients_holding_a_code(client, registered, browser, monkeypatch):
    approve(browser, consent_url(client, registered, pkce()[1]))
    settle_clients()
    monkeypatch.setattr(store, "MAX_OAUTH_CLIENTS", 1)
    with pytest.raises(services.Conflict):
        store.register_oauth_client("extra", "", {}, [CALLBACK])


def test_registration_fails_when_every_client_holds_a_live_token(tokens, monkeypatch):
    settle_clients()
    monkeypatch.setattr(store, "MAX_OAUTH_CLIENTS", 1)
    with pytest.raises(services.Conflict):
        store.register_oauth_client("extra", "", {}, [CALLBACK])


# --- authorization and consent ---


def test_authorize_sends_the_user_to_the_consent_page(client, registered):
    url = consent_url(client, registered, pkce()[1])
    assert url.startswith(f"{PUBLIC_URL}/oauth/consent/")


def test_pending_requests_per_client_are_capped(client, registered):
    for _ in range(store.MAX_PENDING_REQUESTS + 3):
        consent_url(client, registered, pkce()[1])
    assert OAuthAuthorizationRequest.objects.count() == store.MAX_PENDING_REQUESTS


def test_authorize_rejects_another_resource(client, registered):
    response = authorize(client, registered, pkce()[1], resource="https://other.test/mcp")
    assert response.status_code == 302
    answer = query(response.headers["location"])
    assert answer["error"] == "invalid_target"
    assert answer["state"] == "the-state"


def test_authorize_accepts_the_resource_with_a_trailing_slash(client, registered):
    response = authorize(client, registered, pkce()[1], resource=f"{RESOURCE}/")
    assert urlsplit(response.headers["location"]).path.startswith("/oauth/consent/")


def test_consent_needs_a_login(client, registered):
    url = consent_url(client, registered, pkce()[1])
    response = DjangoClient(HTTP_HOST="agenda.test").get(urlsplit(url).path, secure=True)
    assert response.status_code == 302
    assert response["Location"].startswith("/login/?next=/oauth/consent/")


def test_consent_page_names_the_client(client, registered, browser):
    url = consent_url(client, registered, pkce()[1])
    response = browser.get(urlsplit(url).path, secure=True)
    assert response.status_code == 200
    assert b"Claude" in response.content
    assert b"claude.ai" in response.content


def test_consent_approval_returns_a_code_with_the_state(client, registered, browser):
    answer = approve(browser, consent_url(client, registered, pkce()[1]))
    assert answer["state"] == "the-state"
    assert answer["code"]


def test_consent_denial_returns_access_denied(client, registered, browser):
    path = urlsplit(consent_url(client, registered, pkce()[1])).path
    response = browser.post(path, {"decision": "deny"}, secure=True)
    assert response["Location"].startswith(CALLBACK)
    assert query(response["Location"]) == {"error": "access_denied", "state": "the-state"}
    assert not OAuthCode.objects.exists()


def test_consent_is_answered_once(client, registered, browser):
    url = consent_url(client, registered, pkce()[1])
    approve(browser, url)
    response = browser.post(urlsplit(url).path, {"decision": "approve"}, secure=True)
    assert response.status_code == 404
    assert OAuthCode.objects.count() == 1


def test_consent_for_an_unknown_request_is_not_found(browser):
    assert browser.get("/oauth/consent/nope/", secure=True).status_code == 404


# --- tokens ---


def test_access_token_opens_mcp(client, tokens):
    assert tokens["token_type"] == "Bearer"
    assert tokens["expires_in"] == 3600
    response = call_mcp(client, tokens["access_token"])
    assert response.status_code == 200, response.text


def test_code_is_used_once(client, registered, browser):
    verifier, challenge = pkce()
    answer = approve(browser, consent_url(client, registered, challenge))
    form = dict(
        grant_type="authorization_code",
        code=answer["code"],
        redirect_uri=CALLBACK,
        code_verifier=verifier,
    )
    first = token_request(client, registered, **form)
    assert first.status_code == 200
    second = token_request(client, registered, **form)
    assert second.status_code == 400
    assert second.json()["error"] == "invalid_grant"
    # A replayed code may have been stolen, so what it gave out is revoked.
    assert call_mcp(client, first.json()["access_token"]).status_code == 401


def test_code_needs_the_pkce_verifier(client, registered, browser):
    answer = approve(browser, consent_url(client, registered, pkce()[1]))
    response = token_request(
        client,
        registered,
        grant_type="authorization_code",
        code=answer["code"],
        redirect_uri=CALLBACK,
        code_verifier=pkce()[0],
    )
    assert response.status_code == 400


def test_expired_code_is_rejected(client, registered, browser):
    verifier, challenge = pkce()
    answer = approve(browser, consent_url(client, registered, challenge))
    OAuthCode.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    response = token_request(
        client,
        registered,
        grant_type="authorization_code",
        code=answer["code"],
        redirect_uri=CALLBACK,
        code_verifier=verifier,
    )
    assert response.status_code == 400


def refresh(client, registered, refresh_token):
    return token_request(
        client, registered, grant_type="refresh_token", refresh_token=refresh_token
    )


def test_refresh_rotates_the_pair(client, registered, tokens):
    response = refresh(client, registered, tokens["refresh_token"])
    assert response.status_code == 200, response.text
    renewed = response.json()
    assert renewed["refresh_token"] != tokens["refresh_token"]
    assert call_mcp(client, renewed["access_token"]).status_code == 200


def test_a_retried_refresh_works_within_the_grace_period(client, registered, tokens):
    assert refresh(client, registered, tokens["refresh_token"]).status_code == 200
    assert refresh(client, registered, tokens["refresh_token"]).status_code == 200


def test_a_replaced_refresh_token_dies_after_the_grace_period(client, registered, tokens):
    assert refresh(client, registered, tokens["refresh_token"]).status_code == 200
    OAuthToken.objects.filter(replaced_at__isnull=False).update(
        replaced_at=timezone.now() - store.OAUTH_REFRESH_GRACE - timedelta(seconds=1)
    )
    response = refresh(client, registered, tokens["refresh_token"])
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_grant"


def test_refresh_needs_the_client_that_got_it(client, registered, tokens):
    other = register(client).json()
    assert refresh(client, other, tokens["refresh_token"]).status_code == 400


def test_expired_access_token_is_rejected(client, tokens):
    OAuthToken.objects.update(access_expires_at=timezone.now() - timedelta(seconds=1))
    assert call_mcp(client, tokens["access_token"]).status_code == 401


def test_token_for_another_resource_is_rejected(client, tokens):
    OAuthToken.objects.update(resource="https://other.test/mcp")
    assert call_mcp(client, tokens["access_token"]).status_code == 401


def test_deleting_the_token_revokes_it(client, tokens):
    OAuthToken.objects.all().delete()
    assert call_mcp(client, tokens["access_token"]).status_code == 401


def test_api_tokens_still_work_with_oauth_on(client):
    raw = services.create_api_token("laptop")[1]
    assert call_mcp(client, raw).status_code == 200


def test_refresh_token_does_not_open_mcp(client, tokens):
    assert call_mcp(client, tokens["refresh_token"]).status_code == 401
