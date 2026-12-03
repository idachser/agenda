"""Storage and rules of the OAuth authorization server: clients, consent requests,
one-time codes and rotating token pairs. The SDK adapter is backlog.oauth.provider.
"""

import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from django.db.models import Q
from django.utils import timezone
from mcp.server.auth.provider import construct_redirect_uri

from backlog.models import OAuthAuthorizationRequest, OAuthClient, OAuthCode, OAuthToken
from backlog.services import Conflict, InvalidInput, NotFound, hash_token, mutation

OAUTH_ACCESS_PREFIX = "agdo_"
OAUTH_REFRESH_PREFIX = "agdr_"
OAUTH_ACCESS_TTL = timedelta(hours=1)
OAUTH_REFRESH_TTL = timedelta(days=30)
OAUTH_CODE_TTL = timedelta(minutes=5)
OAUTH_REQUEST_TTL = timedelta(minutes=10)
# Claude gives up on a token request after 10 seconds and retries; a refresh token that died
# with the first, unanswered exchange would disconnect the connector.
OAUTH_REFRESH_GRACE = timedelta(minutes=2)
MAX_OAUTH_CLIENTS = 50
# A client this young may still be in the middle of its first authorization.
OAUTH_CLIENT_SETTLING = timedelta(minutes=15)
MAX_PENDING_REQUESTS = 5
CLAUDE_REDIRECT_URI = "https://claude.ai/api/mcp/auth_callback"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1"}
# Only decides what the consent page says: an app on one of these domains (or a subdomain)
# is named, any other gets a warning. It grants nothing, so a missing entry costs a warning.
# Matching is by domain, never by keyword: "claude.ai.evil.example" is not claude.ai.
KNOWN_APP_DOMAINS = {
    "claude.ai": "Claude",
    "claude.com": "Claude",
    "chatgpt.com": "ChatGPT",
    "openai.com": "ChatGPT",
}


def allowed_redirect_uri(uri):
    """Any https address, or http on a loopback address as local clients use.

    Registration is open, as MCP clients register themselves; the consent page shows where
    the code goes, and the user decides there.
    """
    parts = urlsplit(uri)
    if not parts.hostname or parts.fragment:
        return False
    return parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS)


def known_app(uri):
    """The app a redirect URI belongs to, "local" for loopback, or None if unknown."""
    host = urlsplit(uri).hostname or ""
    if host in LOOPBACK_HOSTS:
        return "local"
    for domain, name in KNOWN_APP_DOMAINS.items():
        if host == domain or host.endswith(f".{domain}"):
            return name
    return None


def _purge_oauth(now):
    OAuthAuthorizationRequest.objects.filter(expires_at__lt=now).delete()
    OAuthCode.objects.filter(expires_at__lt=now).delete()
    OAuthToken.objects.filter(
        Q(refresh_expires_at__lt=now)
        | Q(replaced_at__lt=now - OAUTH_REFRESH_GRACE, access_expires_at__lt=now)
    ).delete()


def _live_tokens(now):
    return OAuthToken.objects.filter(refresh_expires_at__gte=now).filter(
        Q(replaced_at__isnull=True) | Q(replaced_at__gte=now - OAUTH_REFRESH_GRACE)
    )


@mutation
def register_oauth_client(client_id, name, info, redirect_uris):
    if not redirect_uris:
        raise InvalidInput("At least one redirect URI is required.")
    for uri in redirect_uris:
        if not allowed_redirect_uri(uri):
            raise InvalidInput(f"Redirect URI {uri!r} is not allowed.")
    now = timezone.now()
    _purge_oauth(now)
    excess = OAuthClient.objects.count() - MAX_OAUTH_CLIENTS + 1
    if excess > 0:
        # Evict rather than refuse, so registration spam cannot lock Claude out. Clients
        # holding a live token, or perhaps still on their way to one, are never evicted.
        idle = (
            OAuthClient.objects.exclude(tokens__in=_live_tokens(now))
            .exclude(created_at__gte=now - OAUTH_CLIENT_SETTLING)
            .exclude(oauthauthorizationrequest__isnull=False)
            .exclude(oauthcode__used_at__isnull=True, oauthcode__isnull=False)
            .order_by("created_at")
            .values_list("pk", flat=True)[:excess]
        )
        idle = list(idle)
        if len(idle) < excess:
            raise Conflict("Too many OAuth clients with live tokens.")
        OAuthClient.objects.filter(pk__in=idle).delete()
    OAuthClient.objects.create(client_id=client_id, name=name[:200], info=info)


def get_oauth_client(client_id):
    """The client's stored registration info, or None."""
    client = OAuthClient.objects.filter(client_id=client_id).first()
    return client.info if client is not None else None


@mutation
def create_authorization_request(client_id, params):
    """Store an authorization waiting for consent and return its id."""
    client = OAuthClient.objects.filter(client_id=client_id).first()
    if client is None:
        raise NotFound("Unknown OAuth client.")
    now = timezone.now()
    _purge_oauth(now)
    # Bounds what a client can pile up by calling /authorize in a loop.
    stale = client.oauthauthorizationrequest_set.order_by("-expires_at").values_list(
        "pk", flat=True
    )[MAX_PENDING_REQUESTS - 1 :]
    OAuthAuthorizationRequest.objects.filter(pk__in=list(stale)).delete()
    request = OAuthAuthorizationRequest.objects.create(
        request_id=secrets.token_urlsafe(32),
        client=client,
        params=params,
        expires_at=now + OAUTH_REQUEST_TTL,
    )
    return request.request_id


def get_authorization_request(request_id):
    """The pending request with its client, or None if it is unknown or expired."""
    return (
        OAuthAuthorizationRequest.objects.select_related("client")
        .filter(request_id=request_id, expires_at__gte=timezone.now())
        .first()
    )


@mutation
def resolve_authorization_request(request_id, approve):
    """Consume a pending request; return the client's redirect URL with the answer."""
    now = timezone.now()
    request = (
        OAuthAuthorizationRequest.objects.select_related("client")
        .filter(request_id=request_id, expires_at__gte=now)
        .first()
    )
    if request is None:
        raise NotFound("This authorization request has expired or was already answered.")
    params = request.params
    request.delete()
    if approve:
        code = secrets.token_urlsafe(32)
        OAuthCode.objects.create(
            code_hash=hash_token(code),
            client=request.client,
            params=params,
            expires_at=now + OAUTH_CODE_TTL,
        )
        answer = {"code": code}
    else:
        answer = {"error": "access_denied"}
    # The SDK matched the redirect URI against the client's registration, and the user saw
    # its host on the consent page before choosing.
    return construct_redirect_uri(params["redirect_uri"], state=params["state"], **answer)


def _revoke_replayed(code_row):
    # RFC 6749 4.1.2: a replayed code may be stolen, so what it gave out is revoked.
    if code_row.token_id is not None:
        OAuthToken.objects.filter(pk=code_row.token_id).delete()


@mutation
def load_authorization_code(client_id, code):
    """The params of an unused code issued to the client, with its expiry, or None."""
    row = OAuthCode.objects.filter(code_hash=hash_token(code), client__client_id=client_id).first()
    if row is None:
        return None
    if row.used_at is not None:
        _revoke_replayed(row)
        return None
    return {**row.params, "expires_at": row.expires_at}


def _issue_tokens(client, scopes, resource, now):
    access = OAUTH_ACCESS_PREFIX + secrets.token_urlsafe(32)
    refresh = OAUTH_REFRESH_PREFIX + secrets.token_urlsafe(32)
    token = OAuthToken.objects.create(
        client=client,
        access_hash=hash_token(access),
        refresh_hash=hash_token(refresh),
        scopes=scopes,
        resource=resource,
        access_expires_at=now + OAUTH_ACCESS_TTL,
        refresh_expires_at=now + OAUTH_REFRESH_TTL,
    )
    return token, {
        "access_token": access,
        "refresh_token": refresh,
        "expires_in": int(OAUTH_ACCESS_TTL.total_seconds()),
        "scopes": scopes,
    }


@mutation
def exchange_authorization_code(client_id, code):
    """Trade a code for a token pair once; None if it was already used."""
    now = timezone.now()
    _purge_oauth(now)
    row = (
        OAuthCode.objects.select_related("client")
        .filter(code_hash=hash_token(code), client__client_id=client_id, expires_at__gte=now)
        .first()
    )
    if row is None:
        raise InvalidInput("The authorization code is invalid or expired.")
    if not OAuthCode.objects.filter(pk=row.pk, used_at__isnull=True).update(used_at=now):
        # Raising would roll the revocation back, hence the return value.
        _revoke_replayed(row)
        return None
    token, response = _issue_tokens(
        row.client, row.params.get("scopes") or [], row.params["resource"], now
    )
    OAuthCode.objects.filter(pk=row.pk).update(token=token)
    return response


def _refreshable(client_id, refresh, now):
    return (
        _live_tokens(now)
        .select_related("client")
        .filter(refresh_hash=hash_token(refresh), client__client_id=client_id)
        .first()
    )


def load_refresh_token(client_id, refresh):
    """The token row of a usable refresh token issued to the client, or None."""
    return _refreshable(client_id, refresh, timezone.now())


@mutation
def exchange_refresh_token(client_id, refresh, scopes=None):
    """Rotate: issue a new pair and retire the refresh token after the grace period."""
    now = timezone.now()
    _purge_oauth(now)
    row = _refreshable(client_id, refresh, now)
    if row is None:
        raise InvalidInput("The refresh token is invalid, expired or already used.")
    OAuthToken.objects.filter(pk=row.pk, replaced_at__isnull=True).update(replaced_at=now)
    scopes = row.scopes if scopes is None else scopes
    return _issue_tokens(row.client, scopes, row.resource, now)[1]


def authenticate_oauth_token(access):
    """The OAuthToken for a live access token, or None."""
    if not isinstance(access, str):
        return None
    access = access.strip()
    if not access.startswith(OAUTH_ACCESS_PREFIX):
        return None
    return (
        OAuthToken.objects.select_related("client")
        .filter(access_hash=hash_token(access), access_expires_at__gte=timezone.now())
        .first()
    )


@mutation
def revoke_oauth_token(raw):
    """Delete the pair that holds the given access or refresh token."""
    hashed = hash_token(raw)
    OAuthToken.objects.filter(Q(access_hash=hashed) | Q(refresh_hash=hashed)).delete()
