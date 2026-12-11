from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from backlog import services
from backlog.models import STATUS_RULES, Author, Item, Project, Source, Status

pytestmark = pytest.mark.django_db

HTMX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def user():
    return User.objects.create_user("me", password="secret")


@pytest.fixture
def ui(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def blog():
    return services.create_project("Django Blog", color="#112233")


def add(title="Something", project="django-blog", **kwargs):
    kwargs.setdefault("summary", "Why it matters")
    kwargs.setdefault("type", "idea")
    return services.add_item(project, title, **kwargs)


def keys(status):
    return list(services.list_items(status=status).values_list("key", flat=True))


# --- login ---


@pytest.mark.parametrize(
    "url",
    [
        "/",
        "/board/done/",
        "/items/new/",
        "/items/BLOG-1/",
        "/items/BLOG-1/notes/",
        "/projects/new/",
    ],
)
def test_pages_require_login(client, url):
    response = client.get(url)
    assert response.status_code == 302
    assert response["Location"].startswith("/login/?next=")


def test_htmx_without_session_gets_hx_redirect_to_current_page(client):
    response = client.post(
        "/items/BLOG-1/move/", HTTP_HX_CURRENT_URL="http://testserver/?project=x", **HTMX
    )
    assert response.status_code == 401
    assert response["HX-Redirect"] == "/login/?next=/%3Fproject%3Dx"


def test_htmx_redirect_drops_a_foreign_host_from_the_current_url(client):
    response = client.post(
        "/items/BLOG-1/move/", HTTP_HX_CURRENT_URL="https://evil.com//evil.com/x?a=1", **HTMX
    )
    assert response["HX-Redirect"] == "/login/?next=/"


def test_login_ignores_foreign_next(client, user):
    response = client.post(
        "/login/", {"username": "me", "password": "secret", "next": "//evil.com/"}
    )
    assert response.status_code == 302
    assert response["Location"] == reverse("board")


def test_pages_load_the_theme_switch(client):
    content = client.get("/login/").content.decode()
    assert 'id="theme-toggle"' in content and "js/theme.js" in content
    assert content.index('localStorage.getItem("theme")') < content.index("css/app.css")


def test_logout_is_post_only(ui):
    assert ui.get("/logout/").status_code == 405
    assert ui.post("/logout/")["Location"] == reverse("login")
    assert ui.get("/").status_code == 302


def test_move_requires_csrf_token(user, blog):
    item = add()
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    client.get("/")
    url = f"/items/{item.key}/move/"
    assert client.post(url, {"status": "ready"}, **HTMX).status_code == 403
    token = client.cookies["csrftoken"].value
    response = client.post(url, {"status": "ready"}, HTTP_X_CSRFTOKEN=token, **HTMX)
    assert response.status_code == 200


# --- board ---


def test_board_shows_columns_counts_and_cards(ui, blog):
    item = add("Write post", source=Source.CHAT)
    response = ui.get("/")
    assert response.status_code == 200
    content = response.content.decode()
    for label in Status.labels:
        assert f"<h2>{label}</h2>" in content
    assert '<span class="count" id="count-backlog">1</span>' in content
    assert item.key in content and "Write post" in content
    assert "--project: #112233" in content
    assert 'aria-label="Chat"' in content and "#icon-src-chat" in content


def test_board_dims_stale_cards_with_their_age(ui, blog):
    stale = add("Old")
    fresh = add("New")
    services.update_item(stale.key, status="review", waiting_for_me=True)
    Item.objects.filter(pk=stale.pk).update(updated_at=timezone.now() - timedelta(days=21))
    content = ui.get("/").content.decode()
    assert f'<div class="card stale" data-key="{stale.key}"' in content
    assert '<span class="badge stale" title="Unchanged since ' in content
    assert ">3w</span>" in content
    assert f'<div class="card" data-key="{fresh.key}"' in content
    assert content.count('class="badge stale"') == 1


def test_board_column_heads_open_their_rule(ui, blog):
    content = ui.get("/").content.decode()
    assert content.count("popovertarget=") == len(Status.values)
    for status, label in Status.choices:
        assert f'popovertarget="rule-{status}" aria-label="About the {label} column"' in content
        rule = f'<div id="rule-{status}" class="column-rule" popover="auto">'
        assert f"{rule}{escape(STATUS_RULES[status])}</div>" in content


def test_board_filters_by_project_and_waiting(ui, blog):
    services.create_project("Shop")
    add("Blog card")
    add("Shop card", project="shop")
    waiting = add("Waiting card")
    services.update_item(waiting.key, waiting_for_me=True)
    assert "Shop card" not in ui.get("/?project=django-blog").content.decode()
    content = ui.get("/?waiting=1").content.decode()
    assert "Waiting card" in content and "Blog card" not in content


def test_board_filters_by_type(ui, blog):
    services.create_project("Shop")
    add("Blog bug", type="bug")
    add("Blog idea")
    add("Shop bug", project="shop", type="bug")
    content = ui.get("/?type=bug").content.decode()
    assert "Blog bug" in content and "Shop bug" in content and "Blog idea" not in content
    assert '<span class="count" id="count-backlog">2</span>' in content
    assert 'data-type="bug"' in content
    content = ui.get("/?type=bug&project=shop").content.decode()
    assert "Shop bug" in content and "Blog bug" not in content


def test_board_type_is_normalized(ui, blog):
    add("Blog bug", type="bug")
    add("Blog idea")
    content = ui.get("/?type=%20bug%20").content.decode()
    assert "Blog bug" in content and "Blog idea" not in content
    assert 'data-type="bug"' in content


def test_sidebar_links_keep_the_type(ui, blog):
    content = ui.get("/?type=bug&project=django-blog").content.decode()
    assert 'href="/?waiting=1&amp;type=bug"' in content
    assert 'href="/?type=bug" class="side-link"' in content
    assert 'href="/?project=django-blog&amp;type=bug" class="side-link active"' in content


def test_links_without_type_are_unchanged(ui, blog):
    content = ui.get("/?project=django-blog").content.decode()
    assert 'href="/?waiting=1" class="side-link' in content
    assert 'href="/" class="side-link' in content
    assert 'href="/?project=django-blog" class="side-link active"' in content
    assert 'data-type=""' in content


def test_type_menu_marks_the_current_type_and_keeps_other_filters(ui, blog):
    content = ui.get("/?project=django-blog&waiting=1&type=bug").content.decode()
    summary = content.split('<summary class="button">', 1)[1].split("</summary>", 1)[0]
    assert 'aria-label="Type"' in summary and "<span>Bug</span>" in summary
    assert 'href="/?project=django-blog&amp;waiting=1">' in content
    assert 'href="/?project=django-blog&amp;waiting=1&amp;type=bug" aria-current="page"' in content
    assert 'href="/?project=django-blog&amp;waiting=1&amp;type=idea">' in content
    assert content.count('aria-current="page"') == 1


def test_type_menu_without_filters(ui, blog):
    content = ui.get("/").content.decode()
    summary = content.split('<summary class="button">', 1)[1].split("</summary>", 1)[0]
    assert "<span>All</span>" in summary
    topbar = content.split('<header class="topbar">', 1)[1].split("</header>", 1)[0]
    assert '<details class="dropdown">' in topbar
    assert 'href="/" aria-current="page"' in content
    assert 'href="/?type=feature">' in content
    assert "&amp;type=" not in content and "?&amp;" not in content


@pytest.mark.parametrize("url", ["/?type=nope", "/board/done/?from=BLOG-1&type=nope"])
def test_unknown_type_is_400(ui, blog, url):
    item = add()
    services.update_item(item.key, status="done")
    assert ui.get(url, **HTMX).status_code == 400


def test_board_unknown_project_is_404(ui, blog):
    assert ui.get("/?project=nope").status_code == 404


def test_board_hides_archived_projects(ui, blog):
    services.create_project("Old")
    add("Old card", project="old")
    Project.objects.filter(slug="old").update(archived=True)
    content = ui.get("/").content.decode()
    assert "Old card" not in content
    assert "Old card" in ui.get("/?project=old").content.decode()


def test_done_column_is_cut_and_show_more_loads_the_rest(ui, blog):
    items = [add(f"Done {n}") for n in range(services.DONE_LIMIT + 2)]
    for item in items:
        services.update_item(item.key, status="done")
    done = keys("done")
    content = ui.get("/").content.decode()
    assert f'data-next-key="{done[services.DONE_LIMIT]}"' in content
    assert '<span class="more-count">2</span>' in content
    shown = content.split('class="more"')[0]
    assert f'data-key="{done[services.DONE_LIMIT - 1]}"' in shown
    assert f'data-key="{done[services.DONE_LIMIT]}"' not in shown
    response = ui.get(f"/board/done/?from={done[services.DONE_LIMIT]}", **HTMX)
    assert response.status_code == 200
    rest = response.content.decode()
    assert rest.count('class="card"') == 2
    assert all(f'data-key="{key}"' in rest for key in done[services.DONE_LIMIT :])


def test_done_rest_applies_the_filters(ui, blog):
    services.create_project("Shop")
    items = [
        add(f"Done {n}", project=project) for n in range(2) for project in ("django-blog", "shop")
    ]
    for item in items:
        services.update_item(item.key, status="done")
    start = keys("done")[0]
    rest = ui.get(f"/board/done/?from={start}&project=shop", **HTMX).content.decode()
    assert rest.count('class="card"') == 2 and "BLOG-" not in rest


def test_done_more_and_rest_follow_the_type(ui, blog):
    for n in range(services.DONE_LIMIT + 1):
        for kind in ("bug", "idea"):
            item = add(f"{kind} {n}", type=kind)
            services.update_item(item.key, status="done")
    bugs = list(services.list_items(status="done", type="bug").values_list("key", flat=True))
    content = ui.get("/?type=bug").content.decode()
    assert f'data-next-key="{bugs[services.DONE_LIMIT]}"' in content
    assert '<span class="more-count">1</span>' in content
    assert f"/board/done/?from={bugs[services.DONE_LIMIT]}&amp;type=bug" in content
    rest = ui.get(f"/board/done/?from={bugs[services.DONE_LIMIT]}&type=bug", **HTMX)
    assert rest.content.decode().count('class="card"') == 1


def test_project_board_shows_description_below_the_columns(ui):
    services.create_project("Shop", description="Line one\nLine two <b>x</b>")
    content = ui.get("/?project=shop").content.decode()
    assert "Line one<br>Line two &lt;b&gt;x&lt;/b&gt;" in content
    assert "<b>x</b>" not in content
    assert content.index("Line one") > content.rindex('data-status="done"')
    assert 'class="project-info"' in ui.get("/?project=shop&waiting=1").content.decode()


def test_board_without_description_has_no_project_info(ui, blog):
    services.create_project("Shop", description="About the shop")
    assert 'class="project-info"' not in ui.get("/?project=django-blog").content.decode()
    assert 'class="project-info"' not in ui.get("/").content.decode()
    assert 'class="project-info"' not in ui.get("/?waiting=1").content.decode()


def test_archived_project_board_has_no_add_link(ui, blog):
    Project.objects.filter(pk=blog.pk).update(archived=True)
    content = ui.get("/?project=django-blog").content.decode()
    assert 'title="New item"' not in content
    assert "/items/new/?project=" not in content


def test_done_rest_with_stale_start_is_400(ui, blog):
    item = add()
    assert ui.get(f"/board/done/?from={item.key}", **HTMX).status_code == 400


# --- move ---


@pytest.fixture
def three(blog):
    return [add(f"Card {n}").key for n in range(3)][::-1]


def test_move_before_anchor(ui, three):
    first, second, third = three
    response = ui.post(f"/items/{third}/move/", {"status": "backlog", "before": first}, **HTMX)
    assert response.status_code == 200
    assert keys("backlog") == [third, first, second]


def test_move_to_end_of_other_column_returns_counts(ui, three):
    ui.post(f"/items/{three[1]}/move/", {"status": "ready"}, **HTMX)
    response = ui.post(f"/items/{three[0]}/move/", {"status": "ready", "before": ""}, **HTMX)
    assert keys("ready") == [three[1], three[0]]
    content = response.content.decode()
    assert '<span class="count" id="count-ready" hx-swap-oob="true">2</span>' in content
    assert '<nav id="sidebar-nav" hx-swap-oob="true">' in content


def test_move_counts_follow_the_filter(ui, three):
    services.update_item(three[0], waiting_for_me=True)
    response = ui.post(f"/items/{three[0]}/move/", {"status": "ready", "waiting": "1"}, **HTMX)
    assert 'id="count-backlog" hx-swap-oob="true">0<' in response.content.decode()


def test_move_with_anchor_hidden_by_the_waiting_filter(ui, three):
    first, second, third = three
    services.update_item(third, waiting_for_me=True)
    ui.post(f"/items/{third}/move/", {"status": "backlog", "before": second, "waiting": "1"})
    assert keys("backlog") == [first, third, second]


def test_move_with_anchor_hidden_by_the_type_filter(ui, three):
    first, second, third = three
    Item.objects.filter(key__in=[first, third]).update(type="bug")
    response = ui.post(
        f"/items/{third}/move/", {"status": "backlog", "before": second, "type": "bug"}, **HTMX
    )
    assert keys("backlog") == [first, third, second]
    content = response.content.decode()
    assert 'id="count-backlog" hx-swap-oob="true">2<' in content
    assert 'href="/?waiting=1&amp;type=bug"' in content
    assert 'href="/?project=django-blog&amp;type=bug"' in content


def test_move_with_unknown_type_is_400(ui, three):
    response = ui.post(f"/items/{three[0]}/move/", {"status": "ready", "type": "nope"}, **HTMX)
    assert response.status_code == 400


@pytest.mark.parametrize(
    "data",
    [
        {"status": "nope"},
        {"status": "ready", "before": "BLOG-1"},
        {"status": "backlog", "before": "X-9"},
    ],
)
def test_move_rejects_bad_input(ui, three, data):
    response = ui.post(f"/items/{three[2]}/move/", data, **HTMX)
    assert response.status_code == 400
    assert response.content


def test_move_response_highlights_the_current_filter(ui, three):
    response = ui.post(
        f"/items/{three[0]}/move/", {"status": "ready", "project": "django-blog"}, **HTMX
    )
    assert '<a href="/?project=django-blog" class="side-link active">' in response.content.decode()


def test_move_unknown_item_and_get(ui, blog):
    assert ui.post("/items/NOPE-1/move/", {"status": "ready"}, **HTMX).status_code == 404
    item = add()
    assert ui.get(f"/items/{item.key}/move/").status_code == 405


# --- detail ---


def test_detail_shows_summary_and_notes(ui, blog):
    item = add(summary="Line one\nLine two")
    services.add_note(item.key, "From Claude", author=Author.CLAUDE)
    content = ui.get(f"/items/{item.key.lower()}/").content.decode()
    assert "Line one<br>Line two" in content
    assert "From Claude" in content


def test_detail_unknown_item_is_404(ui, blog):
    assert ui.get("/items/NOPE-1/").status_code == 404


def edit(item, **changes):
    """POST data as the browser sends it, with the hidden initial values of the form."""
    data = {"title": item.title, "summary": item.summary, "status": item.status}
    data["priority"] = "" if item.priority is None else str(item.priority)
    data["work_state"] = item.work_state
    data["project"] = item.project.slug
    initial = {f"initial-{name}": value for name, value in data.items()}
    if item.waiting_for_me:
        data["waiting_for_me"] = initial["initial-waiting_for_me"] = "on"
    return {**initial, **data, **changes}


def test_edit_updates_fields(ui, blog):
    item = add()
    response = ui.post(
        f"/items/{item.key}/",
        edit(item, title="New", status="review", priority="1", waiting_for_me="on"),
    )
    assert response.status_code == 302
    item.refresh_from_db()
    assert (item.title, item.status, item.priority, item.waiting_for_me) == (
        "New",
        "review",
        1,
        True,
    )


@pytest.mark.parametrize("changes", [{"title": " "}, {"priority": "abc"}, {"priority": "5"}])
def test_edit_rejects_bad_input(ui, blog, changes):
    item = add()
    response = ui.post(f"/items/{item.key}/", edit(item, **changes))
    assert response.status_code == 400
    assert 'class="error"' in response.content.decode()
    item.refresh_from_db()
    assert item.title == "Something"


def test_edit_keeps_changes_made_meanwhile(ui, blog):
    item = add()
    stale = edit(item, title="Renamed")
    services.update_item(item.key, status="running", waiting_for_me=True, summary="By Claude")
    assert ui.post(f"/items/{item.key}/", stale).status_code == 302
    item.refresh_from_db()
    assert (item.title, item.status, item.waiting_for_me, item.summary) == (
        "Renamed",
        "running",
        True,
        "By Claude",
    )


def test_edit_without_changes_does_not_touch_the_item(ui, blog):
    item = add()
    before = item.updated_at
    assert ui.post(f"/items/{item.key}/", edit(item)).status_code == 302
    item.refresh_from_db()
    assert item.updated_at == before


def test_edit_form_renders_hidden_initial_values(ui, blog):
    item = add()
    content = ui.get(f"/items/{item.key}/").content.decode()
    assert 'name="initial-title" value="Something"' in content


def test_add_note_as_me(ui, blog):
    item = add()
    response = ui.post(f"/items/{item.key}/notes/", {"text": "Mine"})
    assert response["Location"] == f"/items/{item.key}/#notes"
    note = item.notes.get()
    assert (note.text, note.author) == ("Mine", Author.ME)


def test_add_empty_note_is_400(ui, blog):
    item = add()
    assert ui.post(f"/items/{item.key}/notes/", {"text": "  "}).status_code == 400
    assert not item.notes.exists()


@pytest.mark.parametrize("key", ["BLOG-99", "blog-99"])
def test_add_note_to_unknown_item_is_404(ui, blog, key):
    assert ui.post(f"/items/{key}/notes/", {"text": "Mine"}).status_code == 404


# --- create ---


def create(**changes):
    return {"project": "django-blog", "title": "Fresh", "type": "bug", "priority": "", **changes}


def test_create_item_from_ui(ui, blog):
    response = ui.post("/items/new/", create(next="/?project=django-blog"))
    assert response["Location"] == "/?project=django-blog"
    item = Item.objects.get(title="Fresh")
    assert (item.source, item.status, item.type) == (Source.UI, Status.BACKLOG, "bug")


def test_create_ignores_foreign_next(ui, blog):
    response = ui.post("/items/new/", create(next="https://evil.com/"))
    assert response["Location"] == reverse("board")


def test_create_form_preselects_project(ui, blog):
    content = ui.get("/items/new/?project=django-blog").content.decode()
    assert '<option value="django-blog" selected>' in content


@pytest.mark.parametrize("changes", [{"title": ""}, {"project": "old"}, {"type": "x"}])
def test_create_rejects_bad_input(ui, blog, changes):
    services.create_project("Old")
    Project.objects.filter(slug="old").update(archived=True)
    assert ui.post("/items/new/", create(**changes)).status_code == 400
    assert not Item.objects.exists()


# --- projects ---


def new_project(**changes):
    return {"name": "Home Lab", "slug": "", "description": "", "color": "#336699", **changes}


def test_project_form_renders(ui):
    response = ui.get("/projects/new/")
    assert response.status_code == 200
    assert 'type="color"' in response.content.decode()


def test_create_project_from_ui(ui):
    response = ui.post("/projects/new/", new_project(description="Servers"))
    assert response["Location"] == "/?project=home-lab"
    project = Project.objects.get(slug="home-lab")
    assert (project.slug, project.key_prefix, project.color, project.description) == (
        "home-lab",
        "LAB",
        "#336699",
        "Servers",
    )


def test_cyrillic_name_needs_a_slug(ui):
    response = ui.post("/projects/new/", new_project(name="Дача"))
    assert response.status_code == 400
    assert "pass a slug explicitly" in response.content.decode()
    response = ui.post("/projects/new/", new_project(name="Дача", slug="Dacha"))
    assert response["Location"] == "/?project=dacha"
    assert Project.objects.filter(name="Дача").exists()


@pytest.mark.parametrize(
    "changes",
    [
        {"name": ""},
        {"name": "x" * 101},
        {"slug": "дача"},
        {"color": "red"},
        {"slug": "django-blog"},
    ],
)
def test_create_project_rejects_bad_input(ui, blog, changes):
    assert ui.post("/projects/new/", new_project(**changes)).status_code == 400
    assert Project.objects.exclude(slug="inbox").count() == 1


def test_create_project_reports_an_archived_slug(ui, blog):
    Project.objects.filter(pk=blog.pk).update(archived=True)
    response = ui.post("/projects/new/", new_project(slug="django-blog"))
    assert "already exists (archived)" in response.content.decode()


def test_new_project_links(ui):
    services.create_project("Shop")
    assert 'href="/projects/new/" title="New project"' in ui.get("/").content.decode()


# --- work state ---


def test_edit_saves_only_work_state(ui, blog):
    item = add()
    response = ui.post(f"/items/{item.key}/", edit(item, work_state="waiting for merge"))
    assert response.status_code == 302
    item.refresh_from_db()
    assert (item.work_state, item.title, item.status) == (
        "waiting for merge",
        "Something",
        "backlog",
    )


def test_edit_keeps_work_state_changed_meanwhile(ui, blog):
    item = add()
    stale = edit(item, title="Renamed")
    services.update_item(item.key, work_state="by Claude")
    assert ui.post(f"/items/{item.key}/", stale).status_code == 302
    item.refresh_from_db()
    assert (item.title, item.work_state) == ("Renamed", "by Claude")


def test_edit_rejects_long_work_state(ui, blog):
    item = add()
    assert ui.post(f"/items/{item.key}/", edit(item, work_state="x" * 81)).status_code == 400


def test_edit_rejects_work_state_on_done_item(ui, blog):
    item = add()
    services.update_item(item.key, status="done")
    item.refresh_from_db()
    response = ui.post(f"/items/{item.key}/", edit(item, work_state="x"))
    assert response.status_code == 400
    assert "done item has no work state" in response.content.decode()


def test_card_shows_work_state_with_key_links(ui, blog):
    item = add()
    services.update_item(item.key, work_state="waiting for BLOG-7")
    content = ui.get("/").content.decode()
    assert (
        '<div class="work-state">waiting for '
        '<a href="/items/BLOG-7/" draggable="false">BLOG-7</a></div>'
    ) in content


def test_card_without_work_state_has_no_line(ui, blog):
    add()
    assert 'class="work-state"' not in ui.get("/").content.decode()


def test_done_rest_partial_renders_work_state(ui, blog):
    items = [add(f"Done {n}") for n in range(services.DONE_LIMIT + 1)]
    for item in items:
        services.update_item(item.key, status="done")
    Item.objects.update(work_state="legacy BLOG-1")
    last = keys("done")[services.DONE_LIMIT]
    content = ui.get(f"/board/done/?from={last}", **HTMX).content.decode()
    assert '<a href="/items/BLOG-1/" draggable="false">BLOG-1</a>' in content


def test_item_page_shows_work_state(ui, blog):
    item = add()
    services.update_item(item.key, work_state="<b>x</b> & BLOG-1")
    content = ui.get(f"/items/{item.key}/").content.decode()
    assert "<dt>Work state</dt>" in content
    assert "&lt;b&gt;x&lt;/b&gt; &amp; " in content
    assert '<a href="/items/BLOG-1/" draggable="false">BLOG-1</a>' in content


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("<script>BLOG-1</script>", "&lt;script&gt;{L}&lt;/script&gt;"),
        ("a & BLOG-1", "a &amp; {L}"),
        ("(BLOG-1)", "({L})"),
        ("UTF-8 and PR-45", "UTF-8 and PR-45"),
        ("blog-1", "blog-1"),
        ("XBLOG-1", "XBLOG-1"),
        ("BLOG-1x", "BLOG-1x"),
        ("X-BLOG-1", "X-BLOG-1"),
        ("BLOG-1-2", "BLOG-1-2"),
        ("BLOG2-1", "BLOG2-1"),
        ("BLOG-1.", "{L}."),
        ("BLOG-01", '<a href="/items/BLOG-01/" draggable="false">BLOG-01</a>'),
        ("BLOG-1, BLOG-2", "{L}, " + '<a href="/items/BLOG-2/" draggable="false">BLOG-2</a>'),
    ],
)
def test_link_keys(blog, text, expected):
    from backlog.context_processors import key_pattern
    from backlog.templatetags.backlog_tags import link_keys

    link = '<a href="/items/BLOG-1/" draggable="false">BLOG-1</a>'
    result = link_keys(text, key_pattern(None)["key_pattern"])
    assert result == expected.replace("{L}", link)


def test_link_keys_without_projects_only_escapes(db):
    from backlog.context_processors import key_pattern
    from backlog.templatetags.backlog_tags import link_keys

    assert link_keys("<i> BLOG-1", key_pattern(None)["key_pattern"]) == "&lt;i&gt; BLOG-1"


def test_link_keys_without_pattern_escapes_the_text():
    from backlog.templatetags.backlog_tags import link_keys

    assert link_keys("<i> BLOG-1", "") == "&lt;i&gt; BLOG-1"


def test_link_keys_links_keys_of_archived_projects(ui, blog):
    add()
    Project.objects.update(archived=True)
    from backlog.context_processors import key_pattern
    from backlog.templatetags.backlog_tags import link_keys

    assert 'href="/items/BLOG-1/"' in link_keys("BLOG-1", key_pattern(None)["key_pattern"])


def test_work_state_key_pattern_costs_one_query_in_total(ui, blog, django_assert_num_queries):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    for n in range(3):
        add(f"Plain {n}")
    with CaptureQueriesContext(connection) as plain:
        ui.get("/")
    for item in Item.objects.all():
        services.update_item(item.key, work_state="waiting for BLOG-1")
    with CaptureQueriesContext(connection) as with_state:
        ui.get("/")
    assert len(with_state) == len(plain) + 1
    with django_assert_num_queries(len(with_state)):
        ui.get("/")


@pytest.mark.parametrize(
    ("source", "label"),
    [
        (Source.CHAT, "Chat"),
        (Source.CLAUDE_CODE, Source.CLAUDE_CODE.label),
        (Source.UI, Source.UI.label),
    ],
)
def test_card_shows_source_icon(ui, blog, source, label):
    add(source=source)
    content = ui.get("/").content.decode()
    assert f'<use href="#icon-src-{source.value}"/>' in content
    assert f'aria-label="{label}"' in content


def test_done_rest_partial_renders_source_icon(ui, blog):
    items = [add(f"Done {n}", source=Source.CLAUDE_CODE) for n in range(services.DONE_LIMIT + 1)]
    for item in items:
        services.update_item(item.key, status="done")
    last = keys("done")[services.DONE_LIMIT]
    content = ui.get(f"/board/done/?from={last}", **HTMX).content.decode()
    assert '<use href="#icon-src-claude_code"/>' in content


def test_item_page_shows_source_icon_and_label(ui, blog):
    item = add(source=Source.CLAUDE_CODE)
    content = ui.get(f"/items/{item.key}/").content.decode()
    assert '<use href="#icon-src-claude_code"/>' in content
    assert Source.CLAUDE_CODE.label in content


@pytest.mark.parametrize(
    ("days", "label"),
    [(0, "0d"), (13, "13d"), (14, "2w"), (59, "8w"), (60, "2mo"), (400, "13mo")],
)
def test_age_label(days, label):
    from backlog.templatetags.backlog_tags import age_label

    assert age_label(timedelta(days=days, hours=5)) == label


# --- inbox and moving to another project ---


def test_sidebar_shows_the_inbox_above_projects(ui, blog):
    add(project="inbox")
    content = ui.get("/?project=inbox").content.decode()
    inbox = content.index('href="/?project=inbox" class="side-link active"')
    assert content.index("All projects") < inbox < content.index('<h2 class="side-heading">')
    assert content.count('class="side-link active"') == 1


def test_new_item_offers_the_inbox_first(ui, blog):
    content = ui.get("/items/new/").content.decode()
    assert content.index('value="inbox"') < content.index('value="django-blog"')


def test_edit_moves_the_item_to_another_project(ui, blog):
    item = add(project="inbox")
    response = ui.post(f"/items/{item.key}/", edit(item, project="django-blog"))
    assert response["Location"] == "/items/BLOG-1/"
    content = ui.get("/items/BLOG-1/").content.decode()
    assert "<dt>Previous keys</dt><dd>INBOX-1</dd>" in content


def test_old_key_redirects_to_the_current_one(ui, blog):
    item = add(project="inbox")
    services.update_item(item.key, project="django-blog")
    response = ui.get("/items/inbox-1/")
    assert (response.status_code, response["Location"]) == (302, "/items/BLOG-1/")
    response = ui.post("/items/INBOX-1/notes/", {"text": "Mine"})
    assert response["Location"] == "/items/BLOG-1/#notes"


def test_post_to_an_old_key_saves_the_edits(ui, blog):
    item = add(project="inbox")
    stale = edit(item, title="Renamed")
    services.update_item(item.key, project="django-blog")
    response = ui.post("/items/INBOX-1/", stale)
    assert response["Location"] == "/items/BLOG-1/"
    item.refresh_from_db()
    assert (item.key, item.title) == ("BLOG-1", "Renamed")


def test_edit_keeps_a_project_archived_meanwhile(ui, blog):
    item = add()
    data = edit(item, title="Renamed")
    Project.objects.filter(pk=blog.pk).update(archived=True)
    assert ui.post(f"/items/{item.key}/", data).status_code == 302
    item.refresh_from_db()
    assert (item.key, item.title) == ("BLOG-1", "Renamed")


def test_edit_keeps_a_move_made_meanwhile(ui, blog):
    item = add(project="inbox")
    data = edit(item, title="Renamed")
    services.update_item(item.key, project="django-blog")
    ui.post(f"/items/{item.key}/", data)
    item.refresh_from_db()
    assert (item.key, item.title) == ("BLOG-1", "Renamed")
