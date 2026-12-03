import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

# Sets up Django, so it must run before anything that imports models.
django_application = get_asgi_application()

from django.conf import settings  # noqa: E402
from django.contrib.staticfiles.handlers import ASGIStaticFilesHandler  # noqa: E402
from django.core.exceptions import ImproperlyConfigured  # noqa: E402
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402

from backlog.mcp_server import build_server  # noqa: E402

MCP_PATH = "/mcp"
# Served by the MCP SDK when OAuth is on (settings.PUBLIC_URL); /oauth/consent/ stays Django's.
OAUTH_PATHS = {
    "/.well-known/oauth-authorization-server",
    f"/.well-known/oauth-protected-resource{MCP_PATH}",
    "/authorize",
    "/token",
    "/register",
}


def mcp_transport_security():
    """Host and Origin checks for /mcp, which never passes through Django's ALLOWED_HOSTS."""
    hosts = []
    origins = []
    allowed_hosts = settings.ALLOWED_HOSTS
    if settings.DEBUG and not allowed_hosts:
        # Django's own fallback for an empty ALLOWED_HOSTS in DEBUG.
        allowed_hosts = ["localhost", "127.0.0.1", "[::1]"]
    for host in allowed_hosts:
        if host == "*" or host.startswith("."):
            # The SDK only matches exact hosts; a wildcard would silently reject everything.
            raise ImproperlyConfigured(
                f"ALLOWED_HOSTS entry {host!r} is a wildcard; /mcp needs exact host names."
            )
        hosts += [host, f"{host}:*"]
        origins += [
            f"{scheme}://{host}{port}" for scheme in ("http", "https") for port in ("", ":*")
        ]
    origins += settings.CSRF_TRUSTED_ORIGINS
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins
    )


def build_application():
    """Route /mcp and the OAuth endpoints to the MCP server and everything else to Django.

    Each call builds a fresh MCP app, because its session manager can run only once.
    """
    django_app = (
        ASGIStaticFilesHandler(django_application) if settings.SERVE_STATIC else django_application
    )
    mcp_application = build_server(settings.PUBLIC_URL).streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=mcp_transport_security(),
    )

    oauth = bool(settings.PUBLIC_URL)

    async def application(scope, receive, send):
        # Django's handler rejects lifespan; the MCP app needs it to start its session manager.
        if scope["type"] == "lifespan":
            await mcp_application(scope, receive, send)
        elif scope["type"] == "http" and scope["path"] in (MCP_PATH, f"{MCP_PATH}/"):
            # The SDK only routes the path without a slash.
            scope = {**scope, "path": MCP_PATH, "raw_path": MCP_PATH.encode()}
            await mcp_application(scope, receive, send)
        elif scope["type"] == "http" and oauth and scope["path"] in OAUTH_PATHS:
            await mcp_application(scope, receive, send)
        else:
            await django_app(scope, receive, send)

    return application


application = build_application()
