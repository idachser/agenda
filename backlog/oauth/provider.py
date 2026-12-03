"""OAuth authorization server for the claude.ai connector, on top of the MCP SDK's.

The SDK serves the endpoints and checks PKCE, client secrets and expiry. What it leaves to the
provider is checked here (the resource indicator) and in backlog.oauth.store, which keeps
everything in the database (allowed redirect URIs, one-time codes, refresh rotation).
"""

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyHttpUrl, ValidationError

from backlog import services
from backlog.db import call_db
from backlog.oauth import store

CONSENT_PATH = "/oauth/consent/"


def same_resource(resource, expected):
    """The SDK's own rule (BearerAuthBackend): compare as URLs, a trailing slash aside."""
    try:
        normalized = str(AnyHttpUrl(resource or ""))
    except ValidationError:
        return False
    return normalized.removesuffix("/") == str(AnyHttpUrl(expected)).removesuffix("/")


def _timestamp(value):
    return int(value.timestamp())


def _token_response(tokens):
    return OAuthToken(
        access_token=tokens["access_token"],
        refresh_token=tokens["refresh_token"],
        expires_in=tokens["expires_in"],
        scope=" ".join(tokens["scopes"]) or None,
    )


class AgendaOAuthProvider:
    def __init__(self, public_url):
        self.public_url = public_url
        self.resource = f"{public_url}/mcp"

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        info = await call_db(store.get_oauth_client, client_id)
        return OAuthClientInformationFull.model_validate(info) if info is not None else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        try:
            await call_db(
                store.register_oauth_client,
                client_info.client_id,
                client_info.client_name or "",
                client_info.model_dump(mode="json", exclude_none=True),
                [str(uri) for uri in client_info.redirect_uris or []],
            )
        except services.InvalidInput as exc:
            raise RegistrationError("invalid_redirect_uri", str(exc)) from exc
        except services.Conflict as exc:
            raise RegistrationError("invalid_client_metadata", str(exc)) from exc

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if params.resource is not None and not same_resource(params.resource, self.resource):
            raise AuthorizeError("invalid_target", f"Unknown resource; use {self.resource}")
        request_id = await call_db(
            store.create_authorization_request,
            client.client_id,
            {
                "state": params.state,
                "scopes": params.scopes or [],
                "code_challenge": params.code_challenge,
                "redirect_uri": str(params.redirect_uri),
                "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
                # A request without a resource is bound to this server all the same.
                "resource": self.resource,
            },
        )
        return f"{self.public_url}{CONSENT_PATH}{request_id}/"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        params = await call_db(store.load_authorization_code, client.client_id, authorization_code)
        if params is None:
            return None
        return AuthorizationCode(
            code=authorization_code,
            scopes=params["scopes"],
            expires_at=params["expires_at"].timestamp(),
            client_id=client.client_id,
            code_challenge=params["code_challenge"],
            redirect_uri=params["redirect_uri"],
            redirect_uri_provided_explicitly=params["redirect_uri_provided_explicitly"],
            resource=params["resource"],
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        try:
            tokens = await call_db(
                store.exchange_authorization_code, client.client_id, authorization_code.code
            )
        except services.InvalidInput as exc:
            raise TokenError("invalid_grant", str(exc)) from exc
        if tokens is None:
            raise TokenError("invalid_grant", "The authorization code was already used.")
        return _token_response(tokens)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        row = await call_db(store.load_refresh_token, client.client_id, refresh_token)
        if row is None:
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=client.client_id,
            scopes=row.scopes,
            expires_at=_timestamp(row.refresh_expires_at),
            resource=row.resource,
        )

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        try:
            tokens = await call_db(
                store.exchange_refresh_token, client.client_id, refresh_token.token, scopes
            )
        except services.InvalidInput as exc:
            raise TokenError("invalid_grant", str(exc)) from exc
        return _token_response(tokens)

    async def load_access_token(self, token: str) -> AccessToken | None:
        # A locked database raises here and becomes a 500: a false 401 would make the client
        # drop credentials that are still valid.
        row = await call_db(store.authenticate_oauth_token, token)
        if row is not None:
            return AccessToken(
                token=token,
                client_id=row.client.client_id,
                scopes=row.scopes,
                expires_at=_timestamp(row.access_expires_at),
                resource=row.resource,
            )
        api_token = await call_db(services.authenticate_token, token)
        if api_token is not None:
            # Tokens from create_token belong to this server; the SDK checks the resource of
            # every token, so they need it too.
            return AccessToken(
                token=token,
                client_id=f"api-token:{api_token.name}",
                scopes=[],
                resource=self.resource,
            )
        return None

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        await call_db(store.revoke_oauth_token, token.token)
