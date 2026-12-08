from datetime import UTC, datetime

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models.deletion import ProtectedError

from backlog.models import STATUS_RULES, Item, ItemType, Project, Status

pytestmark = pytest.mark.django_db


def make_project(slug="django-blog", **kwargs):
    return Project.objects.create(name=slug.title(), slug=slug, **kwargs)


def make_item(project, **kwargs):
    kwargs.setdefault("title", "Something")
    kwargs.setdefault("type", ItemType.IDEA)
    return Item.objects.create(project=project, **kwargs)


def test_project_derives_unique_prefix():
    assert make_project("django-blog").key_prefix == "BLOG"
    assert make_project("flask-blog").key_prefix == "BLOG2"


def test_explicit_prefix_is_kept():
    assert make_project(key_prefix="DJB").key_prefix == "DJB"


def test_item_keys_are_sequential_per_project():
    blog = make_project("django-blog")
    shop = make_project("shop")
    assert [make_item(blog).key, make_item(blog).key] == ["BLOG-1", "BLOG-2"]
    assert make_item(shop).key == "SHOP-1"
    blog.refresh_from_db()
    assert blog.next_number == 3


def test_numbers_are_not_reused_after_delete():
    project = make_project()
    make_item(project)
    make_item(project).delete()
    assert make_item(project).key == "BLOG-3"


def test_caller_supplied_key_is_ignored():
    item = make_item(make_project(), key="HACK-99", number=99)
    assert (item.key, item.number) == ("BLOG-1", 1)


def test_project_with_items_cannot_be_deleted():
    project = make_project()
    make_item(project)
    with pytest.raises(ProtectedError):
        project.delete()


def test_done_at_set_kept_and_cleared():
    item = make_item(make_project())
    assert item.done_at is None

    item.status = Status.DONE
    item.save()
    done_at = item.done_at
    assert done_at is not None

    item.title = "Renamed"
    item.save()
    assert item.done_at == done_at

    item.status = Status.REVIEW
    item.save()
    item.refresh_from_db()
    assert item.done_at is None


def test_done_at_ignores_value_supplied_on_create():
    forged = datetime(2000, 1, 1, tzinfo=UTC)
    item = make_item(make_project(), status=Status.DONE, done_at=forged)
    assert item.done_at != forged


def test_done_at_written_with_update_fields():
    item = make_item(make_project())
    item.status = Status.DONE
    item.save(update_fields=["status"])
    item.refresh_from_db()
    assert item.done_at is not None


def test_queryset_update_cannot_desync_done_at():
    item = make_item(make_project())
    with pytest.raises(IntegrityError):
        Item.objects.filter(pk=item.pk).update(status=Status.DONE)


def test_invalid_choice_rejected_by_db():
    item = make_item(make_project())
    with pytest.raises(IntegrityError):
        Item.objects.filter(pk=item.pk).update(priority=5)


def test_prefix_change_blocked_once_items_exist():
    project = make_project()
    project.key_prefix = "NEW"
    project.full_clean()

    make_item(project)
    with pytest.raises(ValidationError, match="key prefix"):
        project.full_clean()


def test_item_cannot_move_to_another_project():
    item = make_item(make_project())
    item.project = make_project("shop")
    with pytest.raises(ValidationError, match="another project"):
        item.full_clean()


def test_saving_stale_project_keeps_item_counter():
    project = make_project()
    make_item(project)
    stale = Project.objects.get(pk=project.pk)
    make_item(project)

    stale.archived = True
    stale.save()

    assert make_item(project).key == "BLOG-3"
    stale.refresh_from_db()
    assert stale.archived


def test_new_item_passes_full_clean():
    Item(project=make_project(), title="x", type=ItemType.IDEA).full_clean()


def test_default_ordering_is_position_not_status_name():
    project = make_project()
    running = make_item(project, status=Status.RUNNING, position=0)
    done = make_item(project, status=Status.DONE, position=1)
    ready = make_item(project, status=Status.READY, position=2)
    assert list(Item.objects.all()) == [running, done, ready]


def test_done_at_untouched_when_status_not_written():
    item = make_item(make_project())
    item.status = Status.DONE
    item.title = "Renamed"
    item.save(update_fields=["title"])
    assert item.done_at is None
    item.refresh_from_db()
    assert (item.status, item.done_at) == (Status.BACKLOG, None)


def test_updated_at_written_with_update_fields():
    item = make_item(make_project())
    before = item.updated_at
    item.title = "Renamed"
    item.save(update_fields=["title"])
    item.refresh_from_db()
    assert item.updated_at > before


def test_every_status_has_a_rule_in_column_order():
    assert list(STATUS_RULES) == Status.values
    assert all(rule.strip() for rule in STATUS_RULES.values())
