from django.contrib import admin

from backlog.models import (
    INBOX_SLUG,
    ApiToken,
    Item,
    ItemKeyAlias,
    Note,
    OAuthClient,
    OAuthToken,
    Project,
)


def _is_inbox(obj):
    return obj is not None and obj.slug == INBOX_SLUG


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "key_prefix", "archived", "updated_at"]
    list_filter = ["archived"]
    search_fields = ["name", "slug", "key_prefix"]
    prepopulated_fields = {"slug": ("name",)}
    readonly_fields = ["next_number", "created_at", "updated_at"]

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if _is_inbox(obj):
            fields += ["slug", "key_prefix", "archived"]
        elif obj is not None and obj.items.exists():
            fields.append("key_prefix")
        return fields

    def get_prepopulated_fields(self, request, obj=None):
        # A prepopulated field must be in the form; the Inbox's slug is read-only.
        return {} if _is_inbox(obj) else super().get_prepopulated_fields(request, obj)

    def has_delete_permission(self, request, obj=None):
        # Bulk delete checks this per object too.
        return not _is_inbox(obj) and super().has_delete_permission(request, obj)


class KeyAliasInline(admin.TabularInline):
    model = ItemKeyAlias
    extra = 0
    fields = ["key", "created_at"]
    readonly_fields = fields
    verbose_name = "previous key"

    def has_add_permission(self, request, obj=None):
        return False


class NoteInline(admin.TabularInline):
    model = Note
    extra = 0
    readonly_fields = ["created_at"]


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = [
        "key",
        "title",
        "project",
        "type",
        "status",
        "priority",
        "waiting_for_me",
        "source",
        "updated_at",
    ]
    list_filter = ["project", "status", "type", "source", "waiting_for_me"]
    search_fields = ["key", "title", "summary", "key_aliases__key"]
    list_select_related = ["project"]
    readonly_fields = ["key", "number", "done_at", "created_at", "updated_at"]
    inlines = [KeyAliasInline, NoteInline]

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj is not None:
            fields.append("project")
        return fields

    def get_inlines(self, request, obj):
        # A new item has no previous keys.
        return self.inlines if obj is not None else [NoteInline]


@admin.register(Note)
class NoteAdmin(admin.ModelAdmin):
    list_display = ["item", "author", "created_at"]
    list_filter = ["author"]
    list_select_related = ["item"]
    search_fields = ["text", "item__key"]


@admin.register(ApiToken)
class ApiTokenAdmin(admin.ModelAdmin):
    # Tokens are created with `manage.py create_token`, the only place the raw token can be
    # shown once. Deleting a token here revokes it.
    list_display = ["name", "created_at", "last_used_at"]
    fields = ["name", "created_at", "last_used_at"]
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(OAuthClient)
class OAuthClientAdmin(ReadOnlyAdmin):
    # Registered by Claude itself; deleting a client also revokes its tokens.
    list_display = ["__str__", "client_id", "created_at"]
    fields = ["name", "client_id", "created_at"]
    readonly_fields = fields


@admin.register(OAuthToken)
class OAuthTokenAdmin(ReadOnlyAdmin):
    # Deleting a token revokes it; the client then has to ask for consent again.
    list_display = [
        "client",
        "created_at",
        "access_expires_at",
        "refresh_expires_at",
        "replaced_at",
    ]
    fields = list_display + ["resource"]
    readonly_fields = fields
