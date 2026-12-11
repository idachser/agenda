"""Board services."""

from django.db.models import Count, Q
from django.utils import timezone

from backlog.models import INBOX_SLUG, STALE_AFTER, STATUS_RULES, Item, Project, Status
from backlog.services.base import InvalidInput, NotFound
from backlog.services.items import _get_item, list_items

DONE_LIMIT = 20


def column_counts(project=None, waiting_for_me=None, type=None):
    """Number of items per status column, every status present."""
    items = list_items(project=project, type=type, waiting_for_me=waiting_for_me).order_by()
    counts = dict(items.values_list("status").annotate(count=Count("id")))
    return {status: counts.get(status, 0) for status in Status.values}


def _stale_for(item, now):
    """How long the item has gone unchanged, once that reaches its column's limit; else None."""
    limit = STALE_AFTER.get(item.status)
    if limit is None:
        return None
    age = now - item.updated_at
    return age if age >= limit else None


def board(project=None, waiting_for_me=None, type=None, done_limit=DONE_LIMIT, now=None):
    """Columns in status order; Done shows only its first `done_limit` cards.

    Each column is a dict with status, label, rule (what the column means), items and count
    (the full count). Done also carries `more` (hidden cards) and `next_key`, the first
    hidden card, which the UI uses as the drop anchor below the visible cards and as the
    start of "show more". Every item gets `stale_for`: how long it has gone unchanged once
    that reaches its column's STALE_AFTER, else None.
    """
    if isinstance(done_limit, bool) or not isinstance(done_limit, int) or done_limit < 1:
        raise InvalidInput(f"done_limit must be a positive integer, got {done_limit!r}.")
    items = list_items(project=project, type=type, waiting_for_me=waiting_for_me)
    counts = column_counts(project=project, waiting_for_me=waiting_for_me, type=type)
    by_status = {status: [] for status in Status.values}
    for item in items.exclude(status=Status.DONE):
        by_status[item.status].append(item)
    done = list(items.filter(status=Status.DONE)[: done_limit + 1])
    by_status[Status.DONE] = done[:done_limit]
    now = now or timezone.now()
    columns = []
    for status, label in Status.choices:
        for item in by_status[status]:
            item.stale_for = _stale_for(item, now)
        column = {
            "status": status,
            "label": label,
            "rule": STATUS_RULES[status],
            "items": by_status[status],
            "count": counts[status],
        }
        if status == Status.DONE:
            # Both come from the slice: the count is a separate query, and a write in
            # between must not produce a "show more" without a card to start from.
            hidden = len(done) > done_limit
            column["more"] = max(counts[status] - done_limit, 1) if hidden else 0
            column["next_key"] = done[done_limit].key if hidden else None
        columns.append(column)
    return columns


def done_rest(from_key, project=None, waiting_for_me=None, type=None):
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
    items = list_items(
        project=project, status=Status.DONE, type=type, waiting_for_me=waiting_for_me
    )
    return list(
        items.filter(Q(position__gt=start.position) | Q(position=start.position, id__gte=start.id))
    )


def sidebar():
    """The Inbox and the other active projects, and the open waiting count.

    Each project carries its open (not done) item count as `open_count`.
    """
    projects = list(
        Project.objects.filter(archived=False).annotate(
            open_count=Count("items", filter=~Q(items__status=Status.DONE))
        )
    )
    inbox = next((project for project in projects if project.slug == INBOX_SLUG), None)
    projects = [project for project in projects if project is not inbox]
    waiting = (
        Item.objects.filter(project__archived=False, waiting_for_me=True)
        .exclude(status=Status.DONE)
        .count()
    )
    return {"inbox": inbox, "projects": projects, "waiting": waiting}
