from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models, transaction
from django.db.models import F, Q
from django.utils import timezone

from backlog.keys import PREFIX_MAX_LENGTH, derive_key_prefix


class ItemType(models.TextChoices):
    IDEA = "idea", "Idea"
    FEATURE = "feature", "Feature"
    BUG = "bug", "Bug"
    TASK = "task", "Task"


class Status(models.TextChoices):
    BACKLOG = "backlog", "Backlog"
    READY = "ready", "Ready"
    RUNNING = "running", "Running"
    REVIEW = "review", "Review"
    DONE = "done", "Done"


STATUS_RULES = {
    Status.BACKLOG: (
        "Captured, not ready to start: open questions remain or no plan is agreed yet. "
        "New items start here."
    ),
    Status.READY: "Questions settled and the plan agreed; work has not started yet.",
    Status.RUNNING: "Work is under way (implementation has started) and not finished yet.",
    Status.REVIEW: "Work done, waiting for the user's check: review, testing or an OK to commit.",
    Status.DONE: "Finished, e.g. committed and deployed, or the user says it is done.",
}

# How long a card may go unchanged before the board dims it; Done cards never are.
STALE_AFTER = {
    Status.BACKLOG: timedelta(days=90),
    Status.READY: timedelta(days=30),
    Status.RUNNING: timedelta(days=14),
    Status.REVIEW: timedelta(days=7),
}


class Source(models.TextChoices):
    CHAT = "chat", "Chat"
    CLAUDE_CODE = "claude_code", "Claude Code"
    UI = "ui", "UI"


class Author(models.TextChoices):
    ME = "me", "Me"
    CLAUDE = "claude", "Claude"


class Priority(models.IntegerChoices):
    HIGH = 1, "High"
    MEDIUM = 2, "Medium"
    LOW = 3, "Low"


INBOX_SLUG = "inbox"


class Project(models.Model):
    name = models.CharField(max_length=100)
    slug = models.SlugField(unique=True)
    key_prefix = models.CharField(
        max_length=PREFIX_MAX_LENGTH,
        unique=True,
        blank=True,
        validators=[RegexValidator(r"^[A-Z]+[0-9]*$", "Uppercase letters, optionally digits.")],
        help_text="Derived from the slug when left empty. Fixed once the project has items.",
    )
    next_number = models.PositiveIntegerField(default=1, editable=False)
    description = models.TextField(blank=True)
    color = models.CharField(
        max_length=7,
        default="#6b7280",
        validators=[RegexValidator(r"^#[0-9a-fA-F]{6}$", "Hex color like #1a2b3c.")],
    )
    archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(next_number__gte=1), name="project_next_number_positive"
            ),
        ]

    def __str__(self):
        return self.name

    def save(self, **kwargs):
        if not self.key_prefix:
            others = Project.objects.exclude(pk=self.pk)
            self.key_prefix = derive_key_prefix(
                self.slug,
                lambda prefix: (
                    others.filter(key_prefix=prefix).exists() or _prefix_in_old_keys(prefix)
                ),
            )
        if not self._state.adding:
            # next_number is only ever advanced by Item.save() via a queryset update; writing
            # back a stale in-memory value would hand out numbers again.
            update_fields = kwargs.get("update_fields")
            if update_fields is None:
                update_fields = [f.name for f in self._meta.concrete_fields if not f.primary_key]
            kwargs["update_fields"] = [name for name in update_fields if name != "next_number"]
        super().save(**kwargs)

    def clean(self):
        stored = None
        if not self._state.adding:
            stored = Project.objects.filter(pk=self.pk).values("slug", "key_prefix").first()
        if stored is not None and stored["slug"] == INBOX_SLUG:
            if self.slug != INBOX_SLUG:
                raise ValidationError({"slug": "The Inbox keeps its slug."})
            if self.archived:
                raise ValidationError({"archived": "The Inbox cannot be archived."})
        prefix_changed = stored is None or stored["key_prefix"] != self.key_prefix
        if self.key_prefix and prefix_changed and _prefix_in_old_keys(self.key_prefix):
            raise ValidationError(
                {"key_prefix": "Old keys of items moved to other projects still use this prefix."}
            )
        if stored is None or not self.items.exists():
            return
        if stored["key_prefix"] != self.key_prefix:
            raise ValidationError(
                {"key_prefix": "The key prefix cannot change once the project has items."}
            )


def _prefix_in_old_keys(prefix):
    # A moved item's old key must never be handed out again, or it would open another card.
    return ItemKeyAlias.objects.filter(key__startswith=f"{prefix}-").exists()


def allocate_key(project_id):
    """Take the project's next item number and return (number, key); call in a transaction."""
    # Increment first, then read: the UPDATE takes the write lock, which makes allocation
    # atomic on SQLite too, where select_for_update is a no-op.
    Project.objects.filter(pk=project_id).update(next_number=F("next_number") + 1)
    prefix, next_number = Project.objects.values_list("key_prefix", "next_number").get(
        pk=project_id
    )
    number = next_number - 1
    return number, f"{prefix}-{number}"


class Item(models.Model):
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="items")
    number = models.PositiveIntegerField(editable=False, validators=[MinValueValidator(1)])
    key = models.CharField(max_length=20, unique=True, editable=False)
    title = models.CharField(max_length=200)
    summary = models.TextField(blank=True)
    type = models.CharField(max_length=10, choices=ItemType)
    status = models.CharField(max_length=10, choices=Status, default=Status.BACKLOG)
    priority = models.PositiveSmallIntegerField(choices=Priority, null=True, blank=True)
    waiting_for_me = models.BooleanField(default=False)
    work_state = models.CharField(max_length=80, blank=True)
    source = models.CharField(max_length=20, choices=Source, default=Source.UI)
    source_ref = models.CharField(max_length=500, blank=True)
    # Order inside a status column across all projects, so the unfiltered board is the
    # one that can be reordered directly.
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    done_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(fields=["project", "number"], name="item_unique_number"),
            models.CheckConstraint(condition=Q(number__gte=1), name="item_number_positive"),
            models.CheckConstraint(
                condition=Q(priority__isnull=True) | Q(priority__in=Priority.values),
                name="item_priority_valid",
            ),
            models.CheckConstraint(condition=Q(type__in=ItemType.values), name="item_type_valid"),
            models.CheckConstraint(condition=Q(status__in=Status.values), name="item_status_valid"),
            models.CheckConstraint(condition=Q(source__in=Source.values), name="item_source_valid"),
            models.CheckConstraint(
                condition=(Q(status=Status.DONE) & Q(done_at__isnull=False))
                | (~Q(status=Status.DONE) & Q(done_at__isnull=True)),
                name="item_done_at_matches_status",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "position"], name="item_column_idx"),
            models.Index(fields=["project", "status"], name="item_project_status_idx"),
        ]

    def __str__(self):
        return f"{self.key} {self.title}"

    def save(self, **kwargs):
        adding = self._state.adding
        update_fields = kwargs.get("update_fields")
        writes_status = update_fields is None or "status" in update_fields
        if writes_status:
            if self.status == Status.DONE:
                if adding or self.done_at is None:
                    self.done_at = timezone.now()
                self.work_state = ""
            else:
                self.done_at = None
        if update_fields is not None:
            extra = {"updated_at"}
            if writes_status:
                extra.add("done_at")
                if self.status == Status.DONE:
                    extra.add("work_state")
            kwargs["update_fields"] = {*update_fields, *extra}

        if not adding:
            super().save(**kwargs)
            return
        with transaction.atomic():
            self.number, self.key = allocate_key(self.project_id)
            super().save(**kwargs)

    def full_clean(self, exclude=None, **kwargs):
        if self._state.adding:
            # Allocated in save(), so a new item cannot have them yet.
            exclude = {*(exclude or ()), "number", "key"}
        super().full_clean(exclude=exclude, **kwargs)

    def clean(self):
        if self._state.adding:
            return
        stored = Item.objects.filter(pk=self.pk).values_list("project_id", "key").first()
        if stored is not None and stored[0] != self.project_id and stored[1] == self.key:
            raise ValidationError(
                {"project": "An item that moves to another project needs a key from that project."}
            )


class ItemKeyAlias(models.Model):
    """A key an item had before it moved to another project; it still finds the item."""

    key = models.CharField(max_length=20, unique=True)
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="key_aliases")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return self.key


class Note(models.Model):
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="notes")
    text = models.TextField()
    author = models.CharField(max_length=10, choices=Author, default=Author.ME)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(author__in=Author.values), name="note_author_valid"),
        ]

    def __str__(self):
        return f"{self.item.key}: {self.text[:50]}"


class ApiToken(models.Model):
    """Bearer token for /mcp. Only a SHA-256 hash is stored; the token is shown once."""

    name = models.CharField(max_length=100, unique=True)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["name"]
        verbose_name = "API token"

    def __str__(self):
        return self.name


class OAuthClient(models.Model):
    """A client registered through OAuth dynamic client registration (the claude.ai connector)."""

    client_id = models.CharField(max_length=100, unique=True, editable=False)
    name = models.CharField(max_length=200, blank=True, editable=False)
    # The SDK's OAuthClientInformationFull as JSON. The client secret is kept as is: the SDK
    # compares it itself, and it is worthless without the user's consent.
    info = models.JSONField(editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "OAuth client"

    def __str__(self):
        return self.name or self.client_id


class OAuthAuthorizationRequest(models.Model):
    """An authorization waiting for the user's consent, between /authorize and the code."""

    request_id = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE)
    params = models.JSONField()
    expires_at = models.DateTimeField()

    def __str__(self):
        return f"{self.client} · until {self.expires_at:%H:%M}"


class OAuthCode(models.Model):
    code_hash = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE)
    params = models.JSONField()
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True)
    # What the code was exchanged for, revoked if the code is replayed.
    token = models.ForeignKey("OAuthToken", null=True, on_delete=models.SET_NULL)

    def __str__(self):
        return f"{self.client} · until {self.expires_at:%H:%M}"


class OAuthToken(models.Model):
    """An access and refresh token pair; only SHA-256 hashes are stored."""

    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE, related_name="tokens")
    access_hash = models.CharField(max_length=64, unique=True, editable=False)
    refresh_hash = models.CharField(max_length=64, unique=True, editable=False)
    scopes = models.JSONField(default=list, editable=False)
    resource = models.CharField(max_length=500, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    access_expires_at = models.DateTimeField(editable=False)
    refresh_expires_at = models.DateTimeField(editable=False)
    # Set when the refresh token was exchanged for a new pair; it stays usable for a short
    # grace period so a retried refresh request does not lock the client out.
    replaced_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "OAuth token"

    def __str__(self):
        return f"{self.client} · {self.created_at:%Y-%m-%d %H:%M}"
