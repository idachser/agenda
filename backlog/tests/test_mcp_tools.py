import json
from unittest import mock

import pytest
from django.db import OperationalError
from mcp import Client

from backlog import services
from backlog.mcp_server import build_server
from backlog.models import STATUS_RULES, Item, Note, Status

# sync_to_async runs the ORM on its own thread, which cannot see data inside the test's
# transaction; transactional tests commit for real and flush afterwards.
pytestmark = [pytest.mark.anyio, pytest.mark.django_db(transaction=True, serialized_rollback=True)]

TOOLS = {
    "list_projects",
    "create_project",
    "add_item",
    "list_items",
    "search_items",
    "get_item",
    "update_item",
    "add_note",
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    async with Client(build_server()) as client:
        yield client


async def call(client, tool, /, **arguments):
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


async def call_error(client, tool, /, **arguments):
    result = await client.call_tool(tool, arguments)
    assert result.is_error
    return result.content[0].text


async def add(client, title="Something", project="django-blog", **kwargs):
    kwargs.setdefault("summary", "Why it matters")
    kwargs.setdefault("type", "idea")
    return await call(client, "add_item", project=project, title=title, **kwargs)


@pytest.fixture
async def blog(client):
    return await call(client, "create_project", name="Django Blog", description="My blog")


async def test_lists_all_tools_with_annotations(client):
    tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert set(tools) == TOOLS
    read_only = {name for name, tool in tools.items() if tool.annotations.read_only_hint}
    assert read_only == {"list_projects", "list_items", "search_items", "get_item"}
    assert tools["update_item"].annotations.destructive_hint is None
    assert tools["add_item"].annotations.destructive_hint is False
    assert "search_items" in tools["add_item"].description
    assert all(tool.description for tool in tools.values())


async def test_column_rules_reach_instructions_and_update_item(client):
    tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    status = tools["update_item"].input_schema["properties"]["status"]["description"]
    for rule in STATUS_RULES.values():
        assert rule in client.instructions
        assert rule in status
    assert "in review waits for the user's check by its column" in client.instructions


async def test_round_trip(client, blog):
    assert blog == {"slug": "django-blog", "name": "Django Blog", "key_prefix": "BLOG"}
    projects = await call(client, "list_projects")
    assert [p["slug"] for p in projects["projects"]] == ["inbox", "django-blog"]
    assert projects["projects"][1]["description"] == "My blog"

    item = await add(client, "Dark mode", summary="Readers asked for it", priority=2)
    assert item == {
        "key": "BLOG-1",
        "title": "Dark mode",
        "status": "backlog",
        "project": "django-blog",
    }
    stored = await Item.objects.aget(key="BLOG-1")
    assert stored.source == "claude_code"

    found = await call(client, "search_items", query="dark")
    assert [i["key"] for i in found["items"]] == ["BLOG-1"]

    updated = await call(client, "update_item", key="blog-1", status="running", priority=0)
    assert updated["status"] == "running"
    await call(client, "add_note", key="BLOG-1", text="Started on the CSS")

    detail = await call(client, "get_item", key="BLOG-1")
    assert detail["priority"] is None
    assert detail["status"] == "running"
    assert detail["summary"] == "Readers asked for it"
    assert detail["done_at"] is None
    assert detail["notes"] == [
        {
            "author": "claude",
            "text": "Started on the CSS",
            "created_at": detail["notes"][0]["created_at"],
        }
    ]


async def test_add_item_keeps_explicit_source(client, blog):
    await add(client, source="chat", source_ref="claude.ai/chat/1")
    stored = await Item.objects.aget(key="BLOG-1")
    assert (stored.source, stored.source_ref) == ("chat", "claude.ai/chat/1")


async def test_update_item_leaves_omitted_fields(client, blog):
    await add(client, priority=1)
    await call(client, "update_item", key="BLOG-1", title="Renamed")
    detail = await call(client, "get_item", key="BLOG-1")
    assert (detail["title"], detail["priority"], detail["summary"]) == (
        "Renamed",
        1,
        "Why it matters",
    )


async def test_update_item_can_clear_waiting_for_me(client, blog):
    await add(client)
    await call(client, "update_item", key="BLOG-1", waiting_for_me=True)
    await call(client, "update_item", key="BLOG-1", waiting_for_me=False)
    assert (await call(client, "get_item", key="BLOG-1"))["waiting_for_me"] is False


async def test_update_item_sets_and_clears_work_state(client, blog):
    await add(client)
    await call(client, "update_item", key="BLOG-1", work_state="waiting for merge")
    assert (await call(client, "get_item", key="BLOG-1"))["work_state"] == "waiting for merge"
    await call(client, "update_item", key="BLOG-1", work_state="")
    assert (await call(client, "get_item", key="BLOG-1"))["work_state"] == ""


async def test_update_item_work_state_on_done_item_is_an_error(client, blog):
    await add(client)
    await call(client, "update_item", key="BLOG-1", status="done")
    message = await call_error(client, "update_item", key="BLOG-1", work_state="x")
    assert "done item has no work state" in message
    assert "done item has no work state" in await call_error(
        client, "update_item", key="BLOG-1", status="done", work_state="x"
    )
    await call(client, "update_item", key="BLOG-1", work_state="")
    await call(client, "update_item", key="BLOG-1", status="running", work_state="again")
    assert (await call(client, "get_item", key="BLOG-1"))["work_state"] == "again"


async def test_update_item_without_changes_is_an_error(client, blog):
    await add(client)
    assert "Nothing to update" in await call_error(client, "update_item", key="BLOG-1")


async def test_list_items_hides_done_by_default(client, blog):
    for title in ["one", "two", "three"]:
        await add(client, title)
    for key in ["BLOG-1", "BLOG-2"]:
        await call(client, "update_item", key=key, status="done")

    open_items = await call(client, "list_items", project="django-blog")
    assert [i["key"] for i in open_items["items"]] == ["BLOG-3"]
    assert open_items["truncated"] is False

    done = await call(client, "list_items", status="done")
    assert [i["key"] for i in done["items"]] == ["BLOG-2", "BLOG-1"]


async def test_list_items_reports_truncation(client, blog):
    for title in ["one", "two", "three"]:
        await add(client, title)
    page = await call(client, "list_items", limit=2)
    assert len(page["items"]) == 2
    assert page["truncated"] is True
    assert (await call(client, "list_items", limit=3))["truncated"] is False


async def test_list_items_filters(client, blog):
    await add(client, "a bug", type="bug")
    await add(client, "an idea")
    await call(client, "update_item", key="BLOG-2", waiting_for_me=True)
    bugs = await call(client, "list_items", type="bug")
    assert [i["key"] for i in bugs["items"]] == ["BLOG-1"]
    waiting = await call(client, "list_items", waiting_for_me=True)
    assert [i["key"] for i in waiting["items"]] == ["BLOG-2"]


async def test_unknown_project_lists_available_slugs(client, blog):
    message = await call_error(
        client, "add_item", project="blg", title="x", summary="y", type="idea"
    )
    assert "Unknown project 'blg'" in message
    assert "django-blog" in message


async def test_unknown_item(client):
    assert "No item with key 'NOPE-1'" in await call_error(client, "get_item", key="nope-1")


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("add_item", {"project": "django-blog", "title": "x", "summary": "y", "type": "epic"}),
        ("update_item", {"key": "BLOG-1", "priority": 4}),
        ("update_item", {"key": "BLOG-1", "status": "archived"}),
        ("list_items", {"limit": 0}),
        ("search_items", {"query": "x", "limit": 101}),
    ],
)
async def test_schema_rejects_invalid_arguments(client, blog, tool, arguments):
    assert "validation error" in await call_error(client, tool, **arguments)


async def test_add_note_is_by_claude(client, blog):
    await add(client)
    await call(client, "add_note", key="BLOG-1", text="Progress")
    assert await Note.objects.filter(author="claude").acount() == 1


async def test_locked_database_is_reported_as_retryable(client, blog):
    with mock.patch.object(
        services, "list_projects", side_effect=OperationalError("database is locked")
    ):
        assert "retry" in await call_error(client, "list_projects")


async def test_other_database_errors_are_hidden(client, blog):
    with mock.patch.object(
        services, "list_projects", side_effect=OperationalError("no such table: x")
    ):
        message = await call_error(client, "list_projects")
    assert "no such table" not in message
    assert "retry" not in message


async def test_done_status_through_update(client, blog):
    await add(client)
    await call(client, "update_item", key="BLOG-1", status="done")
    detail = await call(client, "get_item", key="BLOG-1")
    assert detail["status"] == Status.DONE
    assert detail["done_at"] is not None


async def test_update_item_moves_to_another_project(client, blog):
    tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    project = tools["update_item"].input_schema["properties"]["project"]
    assert "old key keeps working" in project["description"]
    assert "inbox" in client.instructions and "update_item(project=" in client.instructions

    await add(client, project="inbox")
    moved = await call(client, "update_item", key="INBOX-1", project="django-blog")
    assert moved == {
        "key": "BLOG-1",
        "title": "Something",
        "status": "backlog",
        "project": "django-blog",
    }
    item = await call(client, "get_item", key="INBOX-1")
    assert (item["key"], item["previous_keys"]) == ("BLOG-1", ["INBOX-1"])
    assert (await call(client, "get_item", key="BLOG-1"))["previous_keys"] == ["INBOX-1"]
