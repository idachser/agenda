"""Item and note services."""

from django.db.models import Case, F, IntegerField, Max, Q, Value, When
from django.utils import timezone

from backlog.models import Author, Item, ItemKeyAlias, ItemType, Note, Source, Status, allocate_key
from backlog.services.base import UNSET, InvalidInput, NotFound, mutation
from backlog.services.projects import _get_project
from backlog.services.validation import _bool, _choice, _limit, _priority, _text, _validate

# Item.save() derives done_at from status, so validating it beforehand would always fail
# on a move into or out of done; the database constraint still guards it.
_ITEM_SET_ON_SAVE = ["done_at"]

_STATUS_ORDER = Case(
    *[When(status=status, then=Value(index)) for index, status in enumerate(Status.values)],
    output_field=IntegerField(),
)


# --- lookups ---


def _get_item(key, queryset=None):
    key = _text(key, "key", required=True).upper()
    queryset = Item.objects.select_related("project") if queryset is None else queryset
    try:
        return queryset.get(key=key)
    except Item.DoesNotExist:
        pass
    # A key the item had before it moved to another project; the live key always wins.
    try:
        return queryset.get(key_aliases__key=key)
    except Item.DoesNotExist:
        raise NotFound(f"No item with key {key!r}.") from None


def _scoped_items(project, include_archived):
    include_archived = _bool(include_archived, "include_archived")
    items = Item.objects.select_related("project")
    if project is not None:
        return items.filter(project=_get_project(project))
    if not include_archived:
        return items.filter(project__archived=False)
    return items


# --- column order ---


def _make_room(status, *, exclude_pk=None, before=None, at_start=False):
    """Free a position in a status column and return it.

    The column is ordered by (position, id); positions may have gaps but must not tie
    where an item is inserted, or the insert lands on the wrong side of the tied cards.
    """
    column = Item.objects.filter(status=status)
    if exclude_pk is not None:
        column = column.exclude(pk=exclude_pk)
    if before is not None:
        if column.filter(position=before.position).exclude(pk=before.pk).exists():
            # Ties only come from writes outside the services (e.g. admin, default 0).
            items = list(column.order_by("position", "id").only("id", "position"))
            for index, item in enumerate(items):
                item.position = index
            Item.objects.bulk_update(items, ["position"])
            before.refresh_from_db(fields=["position"])
        position = before.position
    elif at_start:
        position = 0
    else:
        top = column.aggregate(top=Max("position"))["top"]
        return 0 if top is None else top + 1
    # A queryset update leaves the neighbours' updated_at alone: reordering is not an edit.
    column.filter(position__gte=position).update(position=F("position") + 1)
    return position


# --- items ---


@mutation
def add_item(project, title, summary, type, priority=None, source=Source.UI, source_ref=""):
    project = _get_project(project)
    if project.archived:
        raise InvalidInput(f"Project {project.slug!r} is archived; pick an active project.")
    item = Item(
        project=project,
        title=_text(title, "title", required=True),
        summary=_text(summary, "summary", required=False),
        type=_choice(type, ItemType, "type"),
        priority=_priority(priority),
        source=_choice(source, Source, "source"),
        source_ref=_text(source_ref, "source_ref", required=False),
        status=Status.BACKLOG,
    )
    _validate(item, exclude=_ITEM_SET_ON_SAVE)
    item.position = _make_room(Status.BACKLOG, at_start=True)
    item.save()
    return item


def get_item(key):
    return _get_item(
        key, Item.objects.select_related("project").prefetch_related("notes", "key_aliases")
    )


@mutation
def update_item(
    key,
    *,
    status=UNSET,
    title=UNSET,
    summary=UNSET,
    priority=UNSET,
    waiting_for_me=UNSET,
    work_state=UNSET,
    project=UNSET,
):
    fields = (status, title, summary, priority, waiting_for_me, work_state, project)
    if all(value is UNSET for value in fields):
        raise InvalidInput(
            "Nothing to update; pass at least one of status, title, summary, priority, "
            "waiting_for_me, work_state, project."
        )
    item = _get_item(key)
    if project is not UNSET:
        _change_project(item, project)
    if title is not UNSET:
        item.title = _text(title, "title", required=True)
    if summary is not UNSET:
        item.summary = _text(summary, "summary", required=False)
    if priority is not UNSET:
        item.priority = _priority(priority)
    if waiting_for_me is not UNSET:
        item.waiting_for_me = _bool(waiting_for_me, "waiting_for_me")
    status_changed = False
    if status is not UNSET:
        status = _choice(status, Status, "status")
        status_changed = status != item.status
        item.status = status
    if work_state is not UNSET:
        item.work_state = _text(work_state, "work_state", required=False)
        if item.work_state and item.status == Status.DONE:
            raise InvalidInput(
                "A done item has no work state; move it out of done first or leave work_state out."
            )
    _validate(item, exclude=_ITEM_SET_ON_SAVE)
    if status_changed:
        item.position = _make_room(item.status, exclude_pk=item.pk, at_start=True)
    item.save()
    return item


def _change_project(item, slug):
    """Give the item the next key of another project; its old key keeps finding it."""
    project = _get_project(slug)
    if project.pk == item.project_id:
        return
    if project.archived:
        raise InvalidInput(f"Project {project.slug!r} is archived; pick an active project.")
    ItemKeyAlias.objects.create(key=item.key, item=item)
    item.project = project
    item.number, item.key = allocate_key(project.pk)


@mutation
def move_item(key, status, before_key=None):
    """Move an item into a status column, right before `before_key` or to the end.

    The anchor is the card the item was dropped in front of. Unlike an index it means the
    same thing on the unfiltered board, a project-filtered board and with archived
    projects hidden.
    """
    item = _get_item(key)
    status = _choice(status, Status, "status")
    before = None
    if before_key is not None:
        try:
            before = _get_item(before_key)
        except NotFound as exc:
            raise InvalidInput(f"Unknown anchor item {before_key!r}.") from exc
        if before.pk == item.pk:
            if status == item.status:
                return item
            raise InvalidInput("An item cannot be placed before itself in another column.")
        if before.status != status:
            raise InvalidInput(f"Anchor {before.key} is in {before.status!r}, not in {status!r}.")
    item.position = _make_room(status, exclude_pk=item.pk, before=before)
    if status == item.status:
        # Item.save always writes updated_at, but reordering is not work on the card: the
        # board would stop flagging a stale card as soon as it is reprioritised.
        Item.objects.filter(pk=item.pk).update(position=item.position)
        return item
    item.status = status
    item.save(update_fields=["status", "position"])
    return item


def list_items(project=None, status=None, type=None, waiting_for_me=None, include_archived=False):
    """Items in board order: columns in status order, then position within a column.

    Returns a lazy QuerySet so callers can slice (e.g. the Done column); evaluate it in
    synchronous code.
    """
    items = _scoped_items(project, include_archived)
    if status is not None:
        items = items.filter(status=_choice(status, Status, "status"))
    if type is not None:
        items = items.filter(type=_choice(type, ItemType, "type"))
    if waiting_for_me is not None:
        items = items.filter(waiting_for_me=_bool(waiting_for_me, "waiting_for_me"))
    return items.alias(status_order=_STATUS_ORDER).order_by("status_order", "position", "id")


def search_items(query, project=None, limit=20, include_archived=False) -> list[Item]:
    """Items whose title, summary or key contain every word of the query, newest first.

    Covers all statuses, done included, since the main use is spotting duplicates.
    In SQLite icontains ignores case only for ASCII letters.
    """
    query = _text(query, "query", required=True)
    words = query.split()
    limit = _limit(limit)
    scoped = _scoped_items(project, include_archived)
    items = scoped
    for word in words:
        items = items.filter(
            Q(title__icontains=word) | Q(summary__icontains=word) | Q(key__icontains=word)
        )
    results = list(items.order_by("-updated_at", "-id")[:limit])
    # A key like BLOG-1 also matches BLOG-10..19 as a substring; the exact one goes first.
    # So does an item whose old key it is, which the words alone do not find.
    exact = None
    if len(words) == 1:
        key = query.upper()
        exact = items.filter(key=key).first() or scoped.filter(key_aliases__key=key).first()
    if exact is not None:
        results = [exact, *(item for item in results if item.pk != exact.pk)][:limit]
    return results


# --- notes ---


@mutation
def add_note(key, text, author=Author.ME):
    item = _get_item(key)
    note = Note(
        item=item,
        text=_text(text, "text", required=True),
        author=_choice(author, Author, "author"),
    )
    _validate(note)
    note.save()
    Item.objects.filter(pk=item.pk).update(updated_at=timezone.now())
    return note
