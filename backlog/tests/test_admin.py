import pytest

from backlog.models import Item, Project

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


def test_key_prefix_readonly_once_items_exist(admin_client):
    project = Project.objects.create(name="Blog", slug="blog")
    url = f"/admin/backlog/project/{project.pk}/change/"
    assert b'name="key_prefix"' in admin_client.get(url).content

    Item.objects.create(project=project, title="x", type="idea")
    assert b'name="key_prefix"' not in admin_client.get(url).content
