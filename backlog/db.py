"""Running ORM code from async code (MCP tools, the OAuth provider)."""

from asgiref.sync import sync_to_async
from django.db import close_old_connections


def _with_connections(fn, *args, **kwargs):
    # These calls are not Django requests, so nothing else closes stale connections here.
    close_old_connections()
    try:
        return fn(*args, **kwargs)
    finally:
        close_old_connections()


async def call_db(fn, *args, **kwargs):
    # One shared thread: concurrent writes queue here instead of contending for the SQLite
    # write lock.
    return await sync_to_async(_with_connections, thread_sensitive=True)(fn, *args, **kwargs)
