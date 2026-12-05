"""Business logic for projects, items, notes, the board and API tokens.

MCP tools and UI views are thin wrappers over these functions. Services are synchronous,
take plain values (slugs, keys, choice strings) and raise only ServiceError subclasses for
problems the caller can fix.
"""

from backlog.services.base import (
    UNSET,
    Conflict,
    InvalidInput,
    NotFound,
    ServiceError,
    mutation,
)
from backlog.services.items import (
    add_item,
    add_note,
    get_item,
    list_items,
    move_item,
    search_items,
    update_item,
)
from backlog.services.kanban import (
    DONE_LIMIT,
    board,
    column_counts,
    done_rest,
    sidebar,
)
from backlog.services.projects import (
    create_project,
    get_project,
    list_projects,
)
from backlog.services.tokens import (
    authenticate_token,
    create_api_token,
    hash_token,
)
from backlog.services.validation import (
    MAX_LIMIT,
)

__all__ = [
    "Conflict",
    "DONE_LIMIT",
    "InvalidInput",
    "MAX_LIMIT",
    "NotFound",
    "ServiceError",
    "UNSET",
    "add_item",
    "add_note",
    "authenticate_token",
    "board",
    "column_counts",
    "create_api_token",
    "create_project",
    "done_rest",
    "get_item",
    "get_project",
    "hash_token",
    "list_items",
    "list_projects",
    "move_item",
    "mutation",
    "search_items",
    "sidebar",
    "update_item",
]
