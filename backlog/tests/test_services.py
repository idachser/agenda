from datetime import timedelta

import pytest
from django.db import IntegrityError
from django.utils import timezone

from backlog import services
from backlog.models import STALE_AFTER, STATUS_RULES, Item, ItemKeyAlias, Project, Status
from backlog.services import Conflict, InvalidInput, NotFound

pytestmark = pytest.mark.django_db


@pytest.fixture
def blog():
    return services.create_project("Django Blog")


@pytest.fixture
def shop():
    return services.create_project("Shop")


def add(project="django-blog", title="Something", **kwargs):
    kwargs.setdefault("summary", "Why it matters")
    kwargs.setdefault("type", "idea")
    return services.add_item(project, title, **kwargs)


def column(status=Status.BACKLOG):
    return list(services.list_items(status=status).values_list("key", flat=True))


def age(item, days=1):
    past = timezone.now() - timedelta(days=days)
    Item.objects.filter(pk=item.pk).update(updated_at=past)
    return past


# --- projects ---


def test_create_project_derives_slug_and_prefix(blog):
    assert (blog.slug, blog.key_prefix, blog.color) == ("django-blog", "BLOG", "#6b7280")


def test_create_project_normalizes_explicit_slug():
    project = services.create_project("X", slug="  My-Slug ", color="#112233")
    assert (project.slug, project.color) == ("my-slug", "#112233")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"name": "  "},
        {"name": "Тест"},
        {"name": "X", "slug": "not a slug"},
        {"name": "X", "color": "red"},
    ],
)
def test_create_project_rejects_bad_input(kwargs):
    with pytest.raises(InvalidInput):
        services.create_project(**kwargs)


def test_create_project_rejects_taken_slug(blog):
    with pytest.raises(InvalidInput, match="already exists"):
        services.create_project("Django Blog")


def test_create_project_says_when_the_taken_slug_is_archived(blog):
    Project.objects.filter(pk=blog.pk).update(archived=True)
    with pytest.raises(InvalidInput, match=r"already exists \(archived\)"):
        services.create_project("Django Blog")


def test_create_project_integrity_error_is_conflict(monkeypatch):
    def fail(*args, **kwargs):
        raise IntegrityError("UNIQUE constraint failed")

    monkeypatch.setattr(Project, "save", fail)
    with pytest.raises(Conflict):
        services.create_project("Race")


def test_list_projects_hides_archived(blog, shop):
    Project.objects.filter(pk=shop.pk).update(archived=True)
    inbox = Project.objects.get(slug="inbox")
    assert services.list_projects() == [inbox, blog]
    assert services.list_projects(include_archived=True) == [inbox, blog, shop]


# --- add_item ---


def test_add_item_goes_to_top_of_backlog(blog):
    first = add()
    second = add()
    assert (first.key, first.status, second.key) == ("BLOG-1", Status.BACKLOG, "BLOG-2")
    assert column() == ["BLOG-2", "BLOG-1"]


def test_add_item_unknown_project_lists_available(blog, shop):
    with pytest.raises(NotFound, match="Available projects: django-blog, inbox, shop"):
        add("blg")


def test_add_item_rejects_archived_project(blog):
    Project.objects.filter(pk=blog.pk).update(archived=True)
    with pytest.raises(InvalidInput, match="archived"):
        add()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"type": "epic"},
        {"priority": 4},
        {"priority": "1"},
        {"priority": True},
        {"source": "email"},
        {"title": " "},
        {"title": "x" * 201},
        {"source_ref": "x" * 501},
    ],
)
def test_add_item_rejects_bad_input(blog, kwargs):
    with pytest.raises(InvalidInput):
        add(**kwargs)
    assert not Item.objects.exists()


# --- get_item / update_item ---


def test_get_item_is_case_insensitive(blog):
    add()
    assert services.get_item(" blog-1 ").key == "BLOG-1"


def test_get_item_unknown_key(blog):
    with pytest.raises(NotFound):
        services.get_item("BLOG-99")


def test_update_item_changes_only_passed_fields(blog):
    add(priority=1, summary="Original")
    item = services.update_item("BLOG-1", title="New", waiting_for_me=True)
    assert (item.title, item.summary, item.priority, item.waiting_for_me) == (
        "New",
        "Original",
        1,
        True,
    )
    assert services.update_item("BLOG-1", priority=None).priority is None


def test_update_item_status_sets_done_at_and_moves_to_top(blog):
    add()
    add()
    services.update_item("BLOG-2", status="ready")
    done = services.update_item("BLOG-1", status="done")
    assert done.done_at is not None
    services.update_item("BLOG-2", status="done")
    assert column(Status.DONE) == ["BLOG-2", "BLOG-1"]
    back = services.update_item("BLOG-1", status="review")
    assert back.done_at is None


def test_update_item_same_status_keeps_position(blog):
    add()
    add()
    services.update_item("BLOG-1", status="backlog")
    assert column() == ["BLOG-2", "BLOG-1"]


@pytest.mark.parametrize(
    "kwargs",
    [{}, {"waiting_for_me": "yes"}, {"status": "doing"}, {"title": ""}],
)
def test_update_item_rejects_bad_input(blog, kwargs):
    add()
    with pytest.raises(InvalidInput):
        services.update_item("BLOG-1", **kwargs)


# --- move_item ---


@pytest.fixture
def five(blog):
    for _ in range(5):
        add()
    assert column() == ["BLOG-5", "BLOG-4", "BLOG-3", "BLOG-2", "BLOG-1"]


def test_move_up_within_column(five):
    services.move_item("BLOG-1", "backlog", before_key="BLOG-4")
    assert column() == ["BLOG-5", "BLOG-1", "BLOG-4", "BLOG-3", "BLOG-2"]


def test_move_down_within_column(five):
    services.move_item("BLOG-5", "backlog", before_key="BLOG-2")
    assert column() == ["BLOG-4", "BLOG-3", "BLOG-5", "BLOG-2", "BLOG-1"]


def test_move_to_end(five):
    services.move_item("BLOG-5", "backlog")
    assert column() == ["BLOG-4", "BLOG-3", "BLOG-2", "BLOG-1", "BLOG-5"]


def test_move_between_columns(five):
    services.move_item("BLOG-3", "ready")
    services.move_item("BLOG-1", "ready")
    services.move_item("BLOG-5", "ready", before_key="BLOG-1")
    assert column(Status.READY) == ["BLOG-3", "BLOG-5", "BLOG-1"]
    assert column() == ["BLOG-4", "BLOG-2"]


def test_move_in_and_out_of_done_sets_done_at(five):
    assert services.move_item("BLOG-1", "done").done_at is not None
    assert services.move_item("BLOG-1", "review").done_at is None


def test_move_keeps_other_projects_order(blog, shop):
    for project in ["django-blog", "shop", "django-blog", "shop", "django-blog"]:
        add(project)
    assert column() == ["BLOG-3", "SHOP-2", "BLOG-2", "SHOP-1", "BLOG-1"]
    # Filtered board shows BLOG-3, BLOG-2, BLOG-1; drag BLOG-1 in front of BLOG-2.
    services.move_item("BLOG-1", "backlog", before_key="BLOG-2")
    assert column() == ["BLOG-3", "SHOP-2", "BLOG-1", "BLOG-2", "SHOP-1"]
    shop_order = list(services.list_items(project="shop").values_list("key", flat=True))
    assert shop_order == ["SHOP-2", "SHOP-1"]


def test_move_leaves_neighbours_updated_at(five):
    items = {key: Item.objects.get(key=key) for key in ["BLOG-4", "BLOG-2"]}
    stamps = {key: age(item) for key, item in items.items()}
    services.move_item("BLOG-1", "backlog", before_key="BLOG-4")
    for key, stamp in stamps.items():
        assert Item.objects.get(key=key).updated_at == stamp


def test_move_within_column_keeps_updated_at(five):
    stamp = age(Item.objects.get(key="BLOG-1"))
    services.move_item("BLOG-1", "backlog", before_key="BLOG-4")
    assert Item.objects.get(key="BLOG-1").updated_at == stamp


def test_move_to_another_column_bumps_updated_at(five):
    stamp = age(Item.objects.get(key="BLOG-1"))
    services.move_item("BLOG-1", "ready")
    assert Item.objects.get(key="BLOG-1").updated_at > stamp


def test_move_handles_tied_positions(blog):
    for _ in range(3):
        add()
    Item.objects.update(position=0)
    assert column() == ["BLOG-1", "BLOG-2", "BLOG-3"]
    services.move_item("BLOG-3", "backlog", before_key="BLOG-2")
    assert column() == ["BLOG-1", "BLOG-3", "BLOG-2"]


def test_move_before_itself_is_noop(five):
    services.move_item("BLOG-3", "backlog", before_key="blog-3")
    assert column() == ["BLOG-5", "BLOG-4", "BLOG-3", "BLOG-2", "BLOG-1"]


@pytest.mark.parametrize(
    ("status", "before_key"),
    [("ready", "BLOG-2"), ("backlog", "BLOG-99"), ("ready", "BLOG-3"), ("later", None)],
)
def test_move_rejects_bad_anchor_or_status(five, status, before_key):
    with pytest.raises(InvalidInput):
        services.move_item("BLOG-3", status, before_key=before_key)


# --- list_items ---


def test_list_items_board_order_and_filters(blog, shop):
    add(type="bug")
    add("shop")
    services.update_item("BLOG-1", status="done")
    services.update_item("SHOP-1", status="running", waiting_for_me=True)
    add(title="Fresh")
    assert list(services.list_items().values_list("key", flat=True)) == [
        "BLOG-2",
        "SHOP-1",
        "BLOG-1",
    ]
    assert [i.key for i in services.list_items(project="django-blog")] == ["BLOG-2", "BLOG-1"]
    assert [i.key for i in services.list_items(type="bug")] == ["BLOG-1"]
    assert [i.key for i in services.list_items(waiting_for_me=True)] == ["SHOP-1"]


def test_list_items_archived_hidden_unless_explicit(blog, shop):
    add()
    add("shop")
    Project.objects.filter(pk=shop.pk).update(archived=True)
    assert [i.key for i in services.list_items()] == ["BLOG-1"]
    assert [i.key for i in services.list_items(include_archived=True)] == ["SHOP-1", "BLOG-1"]
    assert [i.key for i in services.list_items(project="shop")] == ["SHOP-1"]


# --- search_items ---


def test_search_requires_all_words_in_any_field(blog):
    add(title="Dark mode", summary="Users want a dark theme")
    add(title="Dark corners", summary="Fix padding")
    add(title="Theme switcher", summary="Light only")
    assert [i.key for i in services.search_items("DARK theme")] == ["BLOG-1"]
    assert [i.key for i in services.search_items("dark")] == ["BLOG-2", "BLOG-1"]


def test_search_finds_by_key_and_done_items(blog):
    add()
    services.update_item("BLOG-1", status="done")
    assert [i.key for i in services.search_items("blog-1")] == ["BLOG-1"]


def test_search_orders_by_recent_activity_and_limits(blog):
    first = add(title="Dark one")
    add(title="Dark two")
    age(Item.objects.get(key="BLOG-2"))
    assert [i.key for i in services.search_items("dark")] == [first.key, "BLOG-2"]
    assert len(services.search_items("dark", limit=1)) == 1


@pytest.mark.parametrize("kwargs", [{"query": " "}, {"query": "x", "limit": 0}])
def test_search_rejects_bad_input(blog, kwargs):
    with pytest.raises(InvalidInput):
        services.search_items(**kwargs)


# --- add_note ---


def test_add_note_bumps_item_activity(blog):
    item = add()
    stamp = age(item)
    note = services.add_note("blog-1", "  Progress  ")
    assert (note.text, note.author) == ("Progress", "me")
    assert Item.objects.get(pk=item.pk).updated_at > stamp
    assert services.add_note("BLOG-1", "Done", author="claude").author == "claude"
    assert [n.text for n in services.get_item("BLOG-1").notes.all()] == ["Progress", "Done"]


@pytest.mark.parametrize("kwargs", [{"text": " "}, {"text": "x", "author": "bot"}])
def test_add_note_rejects_bad_input(blog, kwargs):
    add()
    with pytest.raises(InvalidInput):
        services.add_note("BLOG-1", **kwargs)


# --- review fixes ---


def test_mixed_case_slug_from_admin_is_found():
    Project.objects.create(name="My Proj", slug="MyProj")
    assert add("myproj").key == "MYPROJ-1"
    with pytest.raises(InvalidInput, match="already exists"):
        services.create_project("Other", slug="myproj")


def test_ambiguous_slug_case_is_rejected():
    Project.objects.create(name="A", slug="MyProj")
    Project.objects.create(name="B", slug="MYPROJ")
    with pytest.raises(InvalidInput, match="ambiguous"):
        add("myproj")
    assert add("MYPROJ").project.name == "B"


def test_choices_and_color_are_stripped(blog):
    item = add(type=" bug ", source=" chat ")
    assert (item.type, item.source) == ("bug", "chat")
    assert services.update_item(item.key, status=" ready ").status == "ready"
    assert services.add_note(item.key, "x", author=" claude ").author == "claude"
    assert services.create_project("Colored", color=" #112233 ").color == "#112233"


@pytest.mark.parametrize(
    "call",
    [
        lambda: services.list_projects(include_archived="false"),
        lambda: services.list_items(include_archived="false"),
        lambda: services.search_items("x", include_archived=1),
    ],
)
def test_include_archived_must_be_bool(call):
    with pytest.raises(InvalidInput):
        call()


def test_search_archive_policy(blog, shop):
    add(title="Dark blog")
    add("shop", title="Dark shop")
    Project.objects.filter(pk=shop.pk).update(archived=True)
    assert [i.key for i in services.search_items("dark")] == ["BLOG-1"]
    assert [i.key for i in services.search_items("dark", include_archived=True)] == [
        "SHOP-1",
        "BLOG-1",
    ]
    assert [i.key for i in services.search_items("dark", project="shop")] == ["SHOP-1"]


def test_search_exact_key_comes_first(blog):
    for _ in range(12):
        add()
    assert [i.key for i in services.search_items("blog-1", limit=2)] == ["BLOG-1", "BLOG-12"]


def test_integrity_error_message_has_no_retry_hint(monkeypatch):
    def fail(*args, **kwargs):
        raise IntegrityError("CHECK constraint failed")

    monkeypatch.setattr(Project, "save", fail)
    with pytest.raises(Conflict) as excinfo:
        services.create_project("Race")
    assert "try again" not in str(excinfo.value)


# --- board ---


def done_items(count, project="django-blog"):
    items = [add(project, f"Done {n}") for n in range(count)]
    for item in items:
        services.update_item(item.key, status="done")
    return list(services.list_items(status="done").values_list("key", flat=True))


def test_board_has_all_columns_with_full_counts(blog):
    add(title="A")
    running = add(title="B")
    services.update_item(running.key, status="running")
    keys = done_items(3)
    columns = services.board(done_limit=2)
    assert [c["status"] for c in columns] == Status.values
    by_status = {c["status"]: c for c in columns}
    assert by_status["backlog"]["count"] == 1
    assert [i.key for i in by_status["running"]["items"]] == [running.key]
    done = by_status["done"]
    assert (done["count"], done["more"], done["next_key"]) == (3, 1, keys[2])
    assert [i.key for i in done["items"]] == keys[:2]


def test_board_columns_carry_their_rule(blog):
    assert {c["status"]: c["rule"] for c in services.board()} == STATUS_RULES


def test_board_done_without_hidden_cards(blog):
    done_items(2)
    done = services.board(done_limit=2)[-1]
    assert (done["more"], done["next_key"]) == (0, None)


def test_board_filters_and_hides_archived(blog, shop):
    add(title="Blog")
    add("shop", title="Shop", summary="x")
    waiting = add(title="Waiting")
    services.update_item(waiting.key, waiting_for_me=True)
    assert services.column_counts(project="shop")["backlog"] == 1
    assert [i.key for i in services.board(waiting_for_me=True)[0]["items"]] == [waiting.key]
    Project.objects.filter(pk=shop.pk).update(archived=True)
    assert services.column_counts()["backlog"] == 2
    assert services.column_counts(project="shop")["backlog"] == 1


def test_board_filters_by_type(blog):
    bug = add(title="Bug", type="bug")
    add(title="Idea")
    by_status = {c["status"]: c for c in services.board(type="bug")}
    assert [i.key for i in by_status["backlog"]["items"]] == [bug.key]
    assert services.column_counts(type="bug")["backlog"] == 1
    assert services.column_counts(type="bug", project="django-blog")["backlog"] == 1
    assert services.column_counts(type="bug", waiting_for_me=True)["backlog"] == 0


def test_board_done_more_counts_only_the_type(blog):
    for n in range(3):
        for kind in ("bug", "feature"):
            item = add(title=f"{kind} {n}", type=kind)
            services.update_item(item.key, status="done")
    bugs = list(services.list_items(status="done", type="bug").values_list("key", flat=True))
    done = services.board(type="bug", done_limit=2)[-1]
    assert (done["count"], done["more"], done["next_key"]) == (3, 1, bugs[2])
    assert [i.key for i in done["items"]] == bugs[:2]
    assert [i.key for i in services.done_rest(bugs[2], type="bug")] == [bugs[2]]


def test_board_rejects_unknown_type(blog):
    with pytest.raises(InvalidInput):
        services.board(type="nope")
    with pytest.raises(InvalidInput):
        services.column_counts(type="nope")


def test_board_more_follows_the_slice_not_the_count(blog, monkeypatch):
    done_items(2)
    stale = {status: 0 for status in Status.values} | {"done": 3}
    monkeypatch.setattr("backlog.services.kanban.column_counts", lambda **kwargs: stale)
    done = services.board(done_limit=2)[-1]
    assert done["count"] == 3
    assert (done["more"], done["next_key"]) == (0, None)


def test_board_rejects_bad_done_limit(blog):
    with pytest.raises(InvalidInput):
        services.board(done_limit=0)


def board_item(key, now):
    return next(i for c in services.board(now=now) for i in c["items"] if i.key == key)


@pytest.mark.parametrize("status", list(STALE_AFTER))
def test_board_marks_cards_unchanged_past_their_column_limit(blog, status):
    item = add()
    services.update_item(item.key, status=status)
    now = timezone.now()
    limit = STALE_AFTER[status]
    Item.objects.filter(pk=item.pk).update(updated_at=now - limit + timedelta(seconds=1))
    assert board_item(item.key, now).stale_for is None
    Item.objects.filter(pk=item.pk).update(updated_at=now - limit)
    assert board_item(item.key, now).stale_for == limit


def test_board_never_marks_done_cards(blog):
    item = add()
    services.update_item(item.key, status="done")
    age(item, days=1000)
    assert board_item(item.key, timezone.now()).stale_for is None


def test_a_note_freshens_a_stale_card(blog):
    item = add()
    age(item, days=100)
    assert board_item(item.key, timezone.now()).stale_for is not None
    services.add_note(item.key, "Still relevant")
    assert board_item(item.key, timezone.now()).stale_for is None


def test_done_rest_starts_at_the_given_card(blog):
    keys = done_items(4)
    assert [i.key for i in services.done_rest(keys[2])] == keys[2:]


def test_done_rest_survives_a_drop_before_the_start(blog):
    keys = done_items(3)
    extra = add(title="Late")
    services.move_item(extra.key, "done", before_key=keys[2])
    rest = [i.key for i in services.done_rest(keys[2])]
    assert rest == [keys[2]]


def test_done_rest_rejects_a_start_that_is_not_done(blog):
    item = add()
    with pytest.raises(InvalidInput):
        services.done_rest(item.key)
    with pytest.raises(InvalidInput):
        services.done_rest("NOPE-1")


def test_sidebar_counts_open_items_of_active_projects(blog, shop):
    add(title="Open")
    done_items(1)
    waiting = add("shop", title="W", summary="x")
    services.update_item(waiting.key, waiting_for_me=True)
    archived = services.create_project("Old")
    old = add("old", title="Old", summary="x")
    services.update_item(old.key, waiting_for_me=True)
    Project.objects.filter(pk=archived.pk).update(archived=True)
    sidebar = services.sidebar()
    assert {p.slug: p.open_count for p in sidebar["projects"]} == {"django-blog": 1, "shop": 1}
    assert sidebar["waiting"] == 1


# --- work_state ---


def test_work_state_is_set_and_cleared(blog):
    item = add()
    assert item.work_state == ""
    assert services.update_item(item.key, work_state="  waiting for merge ").work_state == (
        "waiting for merge"
    )
    assert services.update_item(item.key, work_state="").work_state == ""


def test_work_state_counts_as_a_change(blog):
    item = add()
    with pytest.raises(InvalidInput, match="work_state"):
        services.update_item(item.key)
    services.update_item(item.key, work_state="x")


def test_work_state_longer_than_80_is_rejected(blog):
    item = add()
    with pytest.raises(InvalidInput):
        services.update_item(item.key, work_state="x" * 81)


def test_move_to_done_clears_work_state(blog):
    item = add()
    services.update_item(item.key, work_state="in review")
    services.move_item(item.key, "done")
    assert Item.objects.get(pk=item.pk).work_state == ""


def test_work_state_on_a_done_item_is_rejected(blog):
    item = add()
    services.update_item(item.key, status="done")
    with pytest.raises(InvalidInput, match="done item has no work state"):
        services.update_item(item.key, work_state="x")


def test_work_state_together_with_done_is_rejected(blog):
    item = add()
    with pytest.raises(InvalidInput, match="done item has no work state"):
        services.update_item(item.key, status="done", work_state="x")
    assert Item.objects.get(pk=item.pk).status == "backlog"


def test_empty_work_state_on_a_done_item_is_fine(blog):
    item = add()
    services.update_item(item.key, status="done")
    assert services.update_item(item.key, work_state="").work_state == ""


def test_work_state_while_leaving_done_works(blog):
    item = add()
    services.update_item(item.key, status="done")
    updated = services.update_item(item.key, status="running", work_state="restarted")
    assert (updated.status, updated.work_state) == ("running", "restarted")


def test_reordering_inside_done_keeps_work_state_empty(blog):
    first, second = add(), add()
    services.update_item(first.key, status="done")
    services.update_item(second.key, status="done")
    services.move_item(first.key, "done", before_key=second.key)
    assert Item.objects.get(pk=first.pk).work_state == ""


def test_work_state_survives_other_status_moves(blog):
    item = add()
    services.update_item(item.key, work_state="x")
    services.move_item(item.key, "running")
    assert Item.objects.get(pk=item.pk).work_state == "x"


def test_all_exports_exist():
    assert [name for name in services.__all__ if not hasattr(services, name)] == []


# --- moving to another project ---


def test_move_to_project_gives_a_new_key_and_keeps_the_rest(blog, shop):
    item = add(project="inbox", priority=2)
    services.add_note(item.key, "First thought")
    services.update_item(item.key, status=Status.RUNNING, work_state="drafting")
    before = Item.objects.get(pk=item.pk)

    moved = services.update_item(item.key, project="shop")

    assert (moved.key, moved.project, moved.number) == ("SHOP-1", shop, 1)
    after = Item.objects.get(pk=item.pk)
    assert (after.status, after.position, after.priority, after.work_state) == (
        before.status,
        before.position,
        2,
        "drafting",
    )
    assert after.created_at == before.created_at
    assert after.updated_at > before.updated_at
    assert [note.text for note in after.notes.all()] == ["First thought"]
    assert add(project="inbox").key == "INBOX-2"


def test_old_keys_keep_finding_the_item(blog, shop):
    item = add(project="inbox")
    services.update_item("INBOX-1", project="shop")
    services.update_item("inbox-1", project="django-blog")

    assert services.get_item("INBOX-1").key == "BLOG-1"
    assert services.get_item("SHOP-1").pk == item.pk
    assert [alias.key for alias in services.get_item("BLOG-1").key_aliases.all()] == [
        "INBOX-1",
        "SHOP-1",
    ]
    assert services.update_item("SHOP-1", title="Renamed").key == "BLOG-1"
    assert services.add_note("INBOX-1", "Still here").item.key == "BLOG-1"
    assert services.move_item("INBOX-1", Status.READY).status == Status.READY


def test_move_to_the_same_project_is_a_no_op(blog):
    item = add()
    Project.objects.filter(pk=blog.pk).update(archived=True)
    assert services.update_item(item.key, project="django-blog").key == "BLOG-1"
    assert not item.key_aliases.exists()


def test_move_to_an_archived_project_is_rejected(blog, shop):
    item = add()
    Project.objects.filter(pk=shop.pk).update(archived=True)
    with pytest.raises(InvalidInput, match="archived"):
        services.update_item(item.key, project="shop", title="Not saved either")
    item.refresh_from_db()
    assert (item.key, item.title) == ("BLOG-1", "Something")
    assert not item.key_aliases.exists()


def test_move_to_an_unknown_project_is_rejected(blog):
    item = add()
    with pytest.raises(NotFound, match="Unknown project"):
        services.update_item(item.key, project="nope")


def test_live_key_wins_over_an_old_one(blog):
    item = add()
    other = add()
    ItemKeyAlias.objects.create(key=other.key, item=item)
    assert services.get_item(other.key).pk == other.pk


def test_search_finds_an_old_key(blog, shop):
    add(project="shop", title="Unrelated")
    item = add(project="inbox", title="Moved")
    services.update_item(item.key, project="shop")
    assert [found.key for found in services.search_items("INBOX-1")] == ["SHOP-2"]
    assert services.search_items("INBOX-1", project="django-blog") == []


def test_sidebar_lists_the_inbox_apart(blog):
    add(project="inbox")
    sidebar = services.sidebar()
    assert (sidebar["inbox"].slug, sidebar["inbox"].open_count) == ("inbox", 1)
    assert [project.slug for project in sidebar["projects"]] == ["django-blog"]


def test_failed_move_leaves_no_trace(blog, shop):
    item = add()
    with pytest.raises(InvalidInput):
        services.update_item(item.key, project="shop", status="bogus")
    item.refresh_from_db()
    assert (item.key, item.project) == ("BLOG-1", blog)
    assert not ItemKeyAlias.objects.exists()
    assert add(project="shop").key == "SHOP-1"


def test_move_there_and_back(blog, shop):
    item = add()
    services.update_item("BLOG-1", project="shop")
    back = services.update_item("SHOP-1", project="django-blog")
    assert back.key == "BLOG-2"
    for key in ("BLOG-1", "SHOP-1", "BLOG-2"):
        assert services.get_item(key).pk == item.pk
    assert list(item.key_aliases.values_list("key", flat=True)) == ["BLOG-1", "SHOP-1"]
