import pytest

from backlog.models import ApiToken, Item, ItemKeyAlias, Project

pytestmark = pytest.mark.django_db


def test_create_project_and_item_via_admin(admin_client):
    response = admin_client.post(
        "/admin/backlog/project/add/",
        {"name": "Django Blog", "slug": "django-blog", "key_prefix": "", "color": "#6b7280"},
    )
    assert response.status_code == 302, response.context["adminform"].errors
    project = Project.objects.get(slug="django-blog")

    response = admin_client.post(
        "/admin/backlog/item/add/",
        {
            "project": project.pk,
            "title": "Dark mode",
            "summary": "",
            "type": "feature",
            "status": "backlog",
            "priority": "",
            "source": "ui",
            "source_ref": "",
            "position": 0,
            "notes-TOTAL_FORMS": 0,
            "notes-INITIAL_FORMS": 0,
        },
    )
    assert response.status_code == 302, response.context["adminform"].errors
    assert Item.objects.get().key == "BLOG-1"


def test_admin_save_of_done_item_clears_work_state(admin_client):
    project = Project.objects.create(name="Django Blog", slug="django-blog")
    item = Item.objects.create(project=project, title="Dark mode", type="idea", status="done")
    Item.objects.filter(pk=item.pk).update(work_state="legacy")
    response = admin_client.post(
        f"/admin/backlog/item/{item.pk}/change/",
        {
            "title": "Dark mode",
            "summary": "",
            "type": "idea",
            "status": "done",
            "priority": "",
            "work_state": "legacy",
            "source": "ui",
            "source_ref": "",
            "position": 0,
            "key_aliases-TOTAL_FORMS": 0,
            "key_aliases-INITIAL_FORMS": 0,
            "notes-TOTAL_FORMS": 0,
            "notes-INITIAL_FORMS": 0,
        },
    )
    assert response.status_code == 302, response.context["adminform"].errors
    assert Item.objects.get(pk=item.pk).work_state == ""


def test_key_prefix_readonly_once_items_exist(admin_client):
    project = Project.objects.create(name="Blog", slug="blog")
    url = f"/admin/backlog/project/{project.pk}/change/"
    assert b'name="key_prefix"' in admin_client.get(url).content

    Item.objects.create(project=project, title="x", type="idea")
    assert b'name="key_prefix"' not in admin_client.get(url).content


def test_item_project_readonly_once_created(admin_client):
    project = Project.objects.create(name="Blog", slug="blog")
    item = Item.objects.create(project=project, title="x", type="idea")

    def form_fields(url):
        return admin_client.get(url).context["adminform"].form.fields

    assert "project" in form_fields("/admin/backlog/item/add/")
    assert "project" not in form_fields(f"/admin/backlog/item/{item.pk}/change/")


def test_api_token_admin_hides_hash_and_blocks_add(admin_client):
    token = ApiToken.objects.create(name="laptop", token_hash="f" * 64)

    assert admin_client.get("/admin/backlog/apitoken/add/").status_code == 403
    listing = admin_client.get("/admin/backlog/apitoken/")
    assert "laptop" in listing.content.decode()
    detail = admin_client.get(f"/admin/backlog/apitoken/{token.pk}/change/")
    assert detail.status_code == 200
    assert "f" * 64 not in detail.content.decode()

    response = admin_client.post(f"/admin/backlog/apitoken/{token.pk}/delete/", {"post": "yes"})
    assert response.status_code == 302
    assert not ApiToken.objects.exists()


def test_inbox_can_be_edited_but_not_renamed_archived_or_deleted(admin_client):
    inbox = Project.objects.get(slug="inbox")
    url = f"/admin/backlog/project/{inbox.pk}/change/"
    content = admin_client.get(url).content.decode()
    for field in ("slug", "key_prefix", "archived"):
        assert f'name="{field}"' not in content
    assert f'href="/admin/backlog/project/{inbox.pk}/delete/"' not in content

    response = admin_client.post(
        url,
        {"name": "Someday", "description": "", "color": "#123456"},
    )
    assert response.status_code == 302, response.context["adminform"].errors
    inbox.refresh_from_db()
    assert (inbox.name, inbox.color, inbox.slug, inbox.archived) == (
        "Someday",
        "#123456",
        "inbox",
        False,
    )

    response = admin_client.post(
        "/admin/backlog/project/",
        {"action": "delete_selected", "_selected_action": [inbox.pk], "post": "yes"},
    )
    assert response.status_code == 403
    assert Project.objects.filter(slug="inbox").exists()


def test_item_admin_shows_and_searches_previous_keys(admin_client):
    project = Project.objects.create(name="Django Blog", slug="django-blog")
    item = Item.objects.create(project=project, title="Dark mode", type="idea")
    ItemKeyAlias.objects.create(key="INBOX-7", item=item)
    assert "INBOX-7" in admin_client.get(f"/admin/backlog/item/{item.pk}/change/").content.decode()
    assert "Dark mode" in admin_client.get("/admin/backlog/item/?q=INBOX-7").content.decode()
