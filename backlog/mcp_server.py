"""MCP server: thin async tools over backlog.services.

Each tool hands a synchronous function to sync_to_async, and that function both calls the
services and turns the models into plain dicts, so no lazy query runs in async code.
"""

import logging
from typing import Annotated, Literal

from django.db import OperationalError
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from backlog import services
from backlog.db import call_db
from backlog.models import STATUS_RULES, Source, Status
from backlog.oauth.provider import AgendaOAuthProvider

logger = logging.getLogger(__name__)

DEFAULT_LIST_LIMIT = 50


def _column_rules(separator):
    return separator.join(f"{status}: {rule}" for status, rule in STATUS_RULES.items())


INSTRUCTIONS = f"""\
Personal backlog of projects and their items (ideas, features, bugs, tasks), shown to the \
user as a Kanban board with the columns {", ".join(Status.values)}.
- Projects are addressed by slug; call list_projects to see them.
- If it is unclear which project something belongs to, ask the user, suggesting the \
likely project or the inbox (slug inbox) for items that belong to no project yet. Put an \
item in the inbox without asking only when the user says so. Once an inbox item gets its \
project, move it there with update_item(project=...).
- Before add_item, always call search_items to avoid duplicates. If a matching item \
exists, extend it with add_note or update_item instead of adding a new one.
- Keep the item's card current while you work on it, so the board shows where things \
stand: move it as the work moves on. The columns mean:
  - {_column_rules("\n  - ")}
- While you wait for a decision of the user, set waiting_for_me and clear it once \
answered. An item in review waits for the user's check by its column: set no flag for \
that, and clear one set earlier when its question is answered. Keep \
work_state on the current step, and add a short note at each move.
- Item keys look like BLOG-12. Responses are compact; call get_item for the summary and \
notes of one item."""

ItemTypeArg = Literal["idea", "feature", "bug", "task"]
StatusArg = Literal["backlog", "ready", "running", "review", "done"]

ProjectSlug = Annotated[str, Field(description="Project slug from list_projects.")]
OptionalProject = Annotated[
    str | None, Field(description="Project slug from list_projects; omit for all projects.")
]
Key = Annotated[str, Field(description="Item key, e.g. BLOG-12.")]
TargetProject = Annotated[
    str | None,
    Field(
        description=(
            "Move the item to this project (slug from list_projects). It gets the next key "
            "there; the old key keeps working."
        )
    ),
]
Limit = Annotated[
    int, Field(ge=1, le=services.MAX_LIMIT, description="Maximum number of items, 1-100.")
]

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
ADDITIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
# destructiveHint is left at its default (true): update_item overwrites fields without history.
OVERWRITING = ToolAnnotations(readOnlyHint=False, idempotentHint=True, openWorldHint=False)


def _is_lock_error(exc):
    message = str(exc).lower()
    return "database is locked" in message or "database is busy" in message


async def _call(fn, *args, **kwargs):
    try:
        return await call_db(fn, *args, **kwargs)
    except services.ServiceError as exc:
        raise ToolError(str(exc)) from exc
    except OperationalError as exc:
        if not _is_lock_error(exc):
            raise
        logger.warning("MCP call hit a locked database: %s", exc)
        raise ToolError("Database is busy, retry in a moment.") from exc


class ApiTokenVerifier:
    """Accepts the bearer tokens created with `manage.py create_token`."""

    async def verify_token(self, token: str) -> AccessToken | None:
        # A locked database raises here and becomes a 500: a false 401 would make the client
        # drop credentials that are still valid.
        api_token = await call_db(services.authenticate_token, token)
        if api_token is None:
            return None
        return AccessToken(token=token, client_id=f"api-token:{api_token.name}", scopes=[])


_TOOLS = []


def _tool(annotations):
    def register(fn):
        _TOOLS.append((fn, annotations))
        return fn

    return register


def build_server(public_url=""):
    """The MCP server; with a public URL it is also the OAuth server for claude.ai.

    Without one, only tokens from create_token are accepted.
    """
    if public_url:
        provider = AgendaOAuthProvider(public_url)
        server = MCPServer(
            name="agenda",
            instructions=INSTRUCTIONS,
            auth_server_provider=provider,
            auth=AuthSettings(
                issuer_url=public_url,
                resource_server_url=provider.resource,
                validate_token_resource=True,
                client_registration_options=ClientRegistrationOptions(enabled=True),
                revocation_options=RevocationOptions(enabled=False),
            ),
        )
    else:
        server = MCPServer(
            name="agenda",
            instructions=INSTRUCTIONS,
            token_verifier=ApiTokenVerifier(),
            # The SDK requires an issuer even without an OAuth server; nothing uses it here.
            auth=AuthSettings(issuer_url="http://localhost", resource_server_url=None),
        )
    for fn, annotations in _TOOLS:
        server.add_tool(fn, annotations=annotations)
    return server


def _compact(item):
    return {
        "key": item.key,
        "title": item.title,
        "status": item.status,
        "project": item.project.slug,
    }


def _iso(value):
    return value.isoformat() if value is not None else None


# --- projects ---


def _list_projects():
    return {
        "projects": [
            {
                "slug": project.slug,
                "name": project.name,
                "description": project.description,
                "key_prefix": project.key_prefix,
            }
            for project in services.list_projects()
        ]
    }


@_tool(READ_ONLY)
async def list_projects() -> dict:
    """List the active projects with their slug, name, description and item key prefix.

    Call this to find the slug for add_item, list_items or search_items when the user names
    a project, or to check whether a project already exists.
    """
    return await _call(_list_projects)


def _create_project(name, description, slug):
    project = services.create_project(name, description=description, slug=slug)
    return {"slug": project.slug, "name": project.name, "key_prefix": project.key_prefix}


@_tool(ADDITIVE)
async def create_project(
    name: Annotated[str, Field(description="Human-readable project name.")],
    description: Annotated[str, Field(description="What the project is about.")] = "",
    slug: Annotated[
        str | None, Field(description="Lowercase slug; derived from the name when omitted.")
    ] = None,
) -> dict:
    """Create a new project.

    Only when the user explicitly asks for a new project. Call list_projects first: the
    project may already exist under a slightly different name. Returns slug, name and the
    key prefix its items will get.
    """
    return await _call(_create_project, name, description, slug)


# --- items ---


def _add_item(project, title, summary, type, priority, source, source_ref):
    item = services.add_item(
        project,
        title,
        summary,
        type,
        priority=priority,
        source=source or Source.CLAUDE_CODE,
        source_ref=source_ref,
    )
    return _compact(item)


@_tool(ADDITIVE)
async def add_item(
    project: ProjectSlug,
    title: Annotated[str, Field(description="Short, specific title (max 200 characters).")],
    summary: Annotated[
        str,
        Field(
            description=(
                "Context that keeps the item understandable in two weeks without this "
                "conversation: why it matters, what was discussed, decisions and open "
                "questions."
            )
        ),
    ],
    type: Annotated[ItemTypeArg, Field(description="Kind of item.")],
    priority: Annotated[
        Literal[1, 2, 3] | None, Field(description="1 high, 2 medium, 3 low; omit if unclear.")
    ] = None,
    source: Annotated[
        Literal["chat", "claude_code"] | None,
        Field(
            description=(
                "Where this comes from: pass chat when talking in claude.ai or the Claude "
                "app, claude_code in Claude Code."
            )
        ),
    ] = None,
    source_ref: Annotated[
        str, Field(description="Optional reference: repository, branch, session link.")
    ] = "",
) -> dict:
    """Save a new item (idea, feature, bug or task) to a project's backlog.

    Use when the user asks to save something to the backlog. ALWAYS call search_items with
    the key words first: if a similar item exists, add a note or update it instead of
    creating a duplicate. The item starts in the backlog column. Returns key, title,
    status and project.
    """
    return await _call(_add_item, project, title, summary, type, priority, source, source_ref)


def _list_items(project, status, type, waiting_for_me, limit):
    items = services.list_items(
        project=project, status=status, type=type, waiting_for_me=waiting_for_me
    )
    if status is None:
        items = items.exclude(status=Status.DONE)
    elif status == Status.DONE:
        items = items.order_by("-done_at", "-id")
    rows = list(items[: limit + 1])
    return {"items": [_compact(item) for item in rows[:limit]], "truncated": len(rows) > limit}


@_tool(READ_ONLY)
async def list_items(
    project: OptionalProject = None,
    status: Annotated[
        StatusArg | None,
        Field(description="Only this column. Omitted: every column except done."),
    ] = None,
    type: Annotated[ItemTypeArg | None, Field(description="Only this kind of item.")] = None,
    waiting_for_me: Annotated[
        bool | None, Field(description="true: only items waiting for the user.")
    ] = None,
    limit: Limit = DEFAULT_LIST_LIMIT,
) -> dict:
    """List items in board order, e.g. "what is in the backlog for project X?".

    Done items are left out unless status is "done"; then the most recently finished come
    first. Returns compact items (key, title, status, project) and truncated=true when more
    items match than the limit.
    """
    return await _call(_list_items, project, status, type, waiting_for_me, limit)


def _search_items(query, project, limit):
    return {"items": [_compact(item) for item in services.search_items(query, project, limit)]}


@_tool(READ_ONLY)
async def search_items(
    query: Annotated[
        str, Field(description="Words that must all appear in the title, summary or key.")
    ],
    project: OptionalProject = None,
    limit: Limit = 20,
) -> dict:
    """Search items by words in title, summary or key, across all statuses including done.

    Call before add_item to find duplicates, and to find an item the user refers to. Try a
    few short key words rather than a whole sentence; case is ignored for ASCII letters
    only, so try both spellings of words with umlauts. Returns compact items, most recently
    updated first.
    """
    return await _call(_search_items, query, project, limit)


def _get_item(key):
    item = services.get_item(key)
    return {
        "key": item.key,
        "project": item.project.slug,
        "title": item.title,
        "summary": item.summary,
        "type": item.type,
        "status": item.status,
        "priority": item.priority,
        "waiting_for_me": item.waiting_for_me,
        "work_state": item.work_state,
        "source": item.source,
        "source_ref": item.source_ref,
        "created_at": _iso(item.created_at),
        "updated_at": _iso(item.updated_at),
        "done_at": _iso(item.done_at),
        "previous_keys": [alias.key for alias in item.key_aliases.all()],
        "notes": [
            {"author": note.author, "text": note.text, "created_at": _iso(note.created_at)}
            for note in item.notes.all()
        ],
    }


@_tool(READ_ONLY)
async def get_item(key: Key) -> dict:
    """Get one item with all fields: summary, priority, source, dates and its notes.

    Call before working on an item or changing it, to know the full context.
    """
    return await _call(_get_item, key)


def _update_item(key, changes):
    return _compact(services.update_item(key, **changes))


@_tool(OVERWRITING)
async def update_item(
    key: Key,
    status: Annotated[
        StatusArg | None,
        Field(description=f"Move to this column. Columns:\n- {_column_rules('\n- ')}"),
    ] = None,
    title: Annotated[str | None, Field(description="New title.")] = None,
    summary: Annotated[
        str | None, Field(description="New summary; replaces the old one completely.")
    ] = None,
    priority: Annotated[
        Literal[0, 1, 2, 3] | None,
        Field(description="1 high, 2 medium, 3 low, 0 removes the priority."),
    ] = None,
    waiting_for_me: Annotated[
        bool | None, Field(description="true when the item needs the user's input or decision.")
    ] = None,
    work_state: Annotated[
        str | None,
        Field(
            description=(
                'Short free-text state of the work, e.g. "waiting for merge", "review in '
                'progress", "waiting for AGENDA-4". Update or clear it (empty string) '
                "whenever the state changes, otherwise it goes stale. At most 80 "
                "characters. A done item has no work state: setting one on a done item "
                "is an error; it is cleared automatically when the item moves to done."
            )
        ),
    ] = None,
    project: TargetProject = None,
) -> dict:
    """Change an item. Omitted fields stay unchanged.

    Move the status as the work moves on; the status parameter says what each column
    means. The summary is replaced as a whole: to record progress or a decision, prefer
    add_note. work_state is a one-line note on where the work stands.
    Returns the compact item.
    """
    changes = {
        name: value
        for name, value in {
            "status": status,
            "title": title,
            "summary": summary,
            "waiting_for_me": waiting_for_me,
            "work_state": work_state,
            "project": project,
        }.items()
        if value is not None
    }
    if priority is not None:
        changes["priority"] = None if priority == 0 else priority
    return await _call(_update_item, key, changes)


# --- notes ---


def _add_note(key, text):
    note = services.add_note(key, text, author="claude")
    return _compact(note.item)


@_tool(ADDITIVE)
async def add_note(
    key: Key,
    text: Annotated[str, Field(description="The note: progress, a decision, a finding.")],
) -> dict:
    """Append a note to an item, e.g. progress made, a decision taken or a finding.

    Prefer this over rewriting the summary. Returns the compact item.
    """
    return await _call(_add_note, key, text)
