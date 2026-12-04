"""Business logic for projects, items and notes.

MCP tools and UI views are thin wrappers over these functions. Services are synchronous,
take plain values (slugs, keys, choice strings) and raise only ServiceError subclasses for
problems the caller can fix.
"""

import functools
import hashlib
import logging
import secrets
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Case, Count, F, IntegerField, Max, Q, Value, When
from django.utils import timezone
from django.utils.text import slugify

from backlog.models import (
    ApiToken,
    Author,
    Item,
    ItemType,
    Note,
    Priority,
    Project,
    Source,
    Status,
)

logger = logging.getLogger(__name__)

MAX_LIMIT = 100
DONE_LIMIT = 20
TOKEN_PREFIX = "agd_"
TOKEN_USAGE_RESOLUTION = timedelta(minutes=5)


class ServiceError(Exception):
    pass


class NotFound(ServiceError):
    pass


class InvalidInput(ServiceError):
    pass


class Conflict(ServiceError):
    pass


class _Unset:
    def __repr__(self):
        return "UNSET"


UNSET = _Unset()

# Item.save() derives done_at from status, so validating it beforehand would always fail
# on a move into or out of done; the database constraint still guards it.
_ITEM_SET_ON_SAVE = ["done_at"]

_STATUS_ORDER = Case(
    *[When(status=status, then=Value(index)) for index, status in enumerate(Status.values)],
    output_field=IntegerField(),
)


def mutation(func):
    # One transaction from the first read to the last write: with SQLite in IMMEDIATE mode
    # it takes the write lock up front, so nothing read here can go stale before saving.
    # This relies on IMMEDIATE; on Postgres the reads would need select_for_update.
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            with transaction.atomic():
                return func(*args, **kwargs)
        except IntegrityError as exc:
            raise Conflict(
                f"Could not save: the change conflicts with existing data ({exc})."
            ) from exc

    return wrapper


# --- input validation ---


def _text(value, field, *, required):
    if not isinstance(value, str):
        raise InvalidInput(f"{field} must be a string.")
    value = value.strip()
    if required and not value:
        raise InvalidInput(f"{field} must not be empty.")
    return value


def _choice(value, choices, field):
    if isinstance(value, str):
        value = value.strip()
    if not isinstance(value, str) or value not in choices.values:
        raise InvalidInput(f"Invalid {field} {value!r}. Allowed: {', '.join(choices.values)}.")
    return choices(value).value


def _priority(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value not in Priority.values:
        raise InvalidInput(
            f"Invalid priority {value!r}. Allowed: 1 (high), 2 (medium), 3 (low) or null."
        )
    return value


def _bool(value, field):
    if not isinstance(value, bool):
        raise InvalidInput(f"{field} must be true or false, got {value!r}.")
    return value


def _limit(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_LIMIT:
        raise InvalidInput(f"limit must be an integer from 1 to {MAX_LIMIT}, got {value!r}.")
    return value


def _validate(obj, exclude=None, validate_unique=True):
    try:
        obj.full_clean(exclude=exclude, validate_unique=validate_unique)
    except ValidationError as exc:
        if hasattr(exc, "error_dict"):
            message = "; ".join(
                f"{field}: {' '.join(messages)}" for field, messages in exc.message_dict.items()
            )
        else:
            message = " ".join(exc.messages)
        raise InvalidInput(message) from exc


# --- lookups ---


def _get_project(slug):
    # Case-insensitive because slugs written outside the services (admin) may be mixed case.
    slug = _text(slug, "project", required=True)
    matches = list(Project.objects.filter(slug__iexact=slug))
    exact = [project for project in matches if project.slug == slug]
    if exact:
        return exact[0]
    if len(matches) == 1:
        return matches[0]
    if matches:
        options = ", ".join(project.slug for project in matches)
        raise InvalidInput(f"Project {slug!r} is ambiguous; use one of: {options}.")
    active = Project.objects.filter(archived=False).values_list("slug", flat=True)
    available = ", ".join(active) or "none yet"
    raise NotFound(f"Unknown project {slug!r}. Available projects: {available}.")


def _get_item(key, queryset=None):
    key = _text(key, "key", required=True).upper()
    queryset = Item.objects.select_related("project") if queryset is None else queryset
    try:
        return queryset.get(key=key)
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


# --- projects ---


def list_projects(include_archived=False):
    projects = Project.objects.all()
    if not _bool(include_archived, "include_archived"):
        projects = projects.filter(archived=False)
    return list(projects)


def get_project(slug):
    return _get_project(slug)


@mutation
def create_project(name, description="", slug=None, color=None):
    name = _text(name, "name", required=True)
    description = _text(description, "description", required=False)
    if slug is None:
        slug = slugify(name)[: Project._meta.get_field("slug").max_length].strip("-")
        if not slug:
            raise InvalidInput(f"Cannot derive a slug from name {name!r}; pass a slug explicitly.")
    else:
        slug = _text(slug, "slug", required=True).lower()
    taken = Project.objects.filter(slug__iexact=slug).first()
    if taken is not None:
        where = " (archived)" if taken.archived else ""
        raise InvalidInput(f"Project {slug!r} already exists{where}.")
    project = Project(name=name, slug=slug, description=description)
    if color is not None:
        project.color = _text(color, "color", required=True)
    _validate(project)
    project.save()
    return project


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
    return _get_item(key, Item.objects.select_related("project").prefetch_related("notes"))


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
):
    fields = (status, title, summary, priority, waiting_for_me, work_state)
    if all(value is UNSET for value in fields):
        raise InvalidInput(
            "Nothing to update; pass at least one of status, title, summary, priority, "
            "waiting_for_me, work_state."
        )
    item = _get_item(key)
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
    items = _scoped_items(project, include_archived)
    for word in words:
        items = items.filter(
            Q(title__icontains=word) | Q(summary__icontains=word) | Q(key__icontains=word)
        )
    results = list(items.order_by("-updated_at", "-id")[:limit])
    # A key like BLOG-1 also matches BLOG-10..19 as a substring; the exact one goes first.
    exact = items.filter(key=query.upper()).first() if len(words) == 1 else None
    if exact is not None:
        results = [exact, *(item for item in results if item.pk != exact.pk)][:limit]
    return results


# --- board ---


def column_counts(project=None, waiting_for_me=None):
    """Number of items per status column, every status present."""
    items = list_items(project=project, waiting_for_me=waiting_for_me).order_by()
    counts = dict(items.values_list("status").annotate(count=Count("id")))
    return {status: counts.get(status, 0) for status in Status.values}


def board(project=None, waiting_for_me=None, done_limit=DONE_LIMIT):
    """Columns in status order; Done shows only its first `done_limit` cards.

    Each column is a dict with status, label, items and count (the full count). Done also
    carries `more` (hidden cards) and `next_key`, the first hidden card, which the UI uses
    as the drop anchor below the visible cards and as the start of "show more".
    """
    if isinstance(done_limit, bool) or not isinstance(done_limit, int) or done_limit < 1:
        raise InvalidInput(f"done_limit must be a positive integer, got {done_limit!r}.")
    items = list_items(project=project, waiting_for_me=waiting_for_me)
    counts = column_counts(project=project, waiting_for_me=waiting_for_me)
    by_status = {status: [] for status in Status.values}
    for item in items.exclude(status=Status.DONE):
        by_status[item.status].append(item)
    done = list(items.filter(status=Status.DONE)[: done_limit + 1])
    by_status[Status.DONE] = done[:done_limit]
    columns = []
    for status, label in Status.choices:
        column = {"status": status, "label": label, "items": by_status[status]}
        column["count"] = counts[status]
        if status == Status.DONE:
            # Both come from the slice: the count is a separate query, and a write in
            # between must not produce a "show more" without a card to start from.
            hidden = len(done) > done_limit
            column["more"] = max(counts[status] - done_limit, 1) if hidden else 0
            column["next_key"] = done[done_limit].key if hidden else None
        columns.append(column)
    return columns


def done_rest(from_key, project=None, waiting_for_me=None):
    """Done cards from `from_key` (the first hidden one) to the end of the column.

    Starting at a card rather than an offset keeps the result right after cards were moved
    into or out of the visible part of Done.
    """
    try:
        start = _get_item(from_key)
    except NotFound as exc:
        raise InvalidInput(f"Unknown start item {from_key!r}.") from exc
    if start.status != Status.DONE:
        raise InvalidInput(f"{start.key} is no longer done; reload the board.")
    items = list_items(project=project, status=Status.DONE, waiting_for_me=waiting_for_me)
    return list(
        items.filter(Q(position__gt=start.position) | Q(position=start.position, id__gte=start.id))
    )


def sidebar():
    """Active projects with their open (not done) item count, and the open waiting count."""
    projects = list(
        Project.objects.filter(archived=False).annotate(
            open_count=Count("items", filter=~Q(items__status=Status.DONE))
        )
    )
    waiting = (
        Item.objects.filter(project__archived=False, waiting_for_me=True)
        .exclude(status=Status.DONE)
        .count()
    )
    return {"projects": projects, "waiting": waiting}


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


# --- API tokens ---


def hash_token(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


@mutation
def create_api_token(name):
    """Create a token and return it with the raw value, which is not stored anywhere."""
    name = _text(name, "name", required=True)
    if ApiToken.objects.filter(name=name).exists():
        raise InvalidInput(f"A token named {name!r} already exists.")
    # 256 random bits: a plain SHA-256 is enough, a slow password hash would only add
    # latency to every MCP request.
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    token = ApiToken(name=name, token_hash=hash_token(raw))
    # The name was checked above; a random hash does not collide.
    _validate(token, validate_unique=False)
    token.save()
    return token, raw


def authenticate_token(raw):
    """Return the ApiToken for a raw bearer token, or None."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    # The SDK cuts exactly "Bearer " off the header, so extra spaces reach us.
    raw = raw.strip()
    token = ApiToken.objects.filter(token_hash=hash_token(raw)).first()
    if token is None:
        return None
    now = timezone.now()
    try:
        ApiToken.objects.filter(pk=token.pk).filter(
            Q(last_used_at__isnull=True) | Q(last_used_at__lt=now - TOKEN_USAGE_RESOLUTION)
        ).update(last_used_at=now)
    except OperationalError:
        # A busy database must not turn a valid token into a 401.
        logger.warning("Could not record use of API token %r", token.name, exc_info=True)
    return token
