"""Kanban UI: thin wrappers over backlog.services."""

import functools
from urllib.parse import urlsplit

from django.contrib.auth.decorators import login_required as django_login_required
from django.contrib.auth.views import redirect_to_login
from django.http import Http404, HttpResponse, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from backlog import services
from backlog.forms import ItemCreateForm, ItemEditForm, NoteForm, ProjectCreateForm
from backlog.models import Author, ItemType, Source
from backlog.oauth import store


def login_required(view):
    """Django's login_required, but an HTMX request gets a 401 with HX-Redirect.

    A plain 302 would make htmx follow it and swap the login page into the board. The
    `next` is the page the user is on, not the URL of the HTMX request.
    """
    protected = django_login_required(view)

    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.headers.get("HX-Request") and not request.user.is_authenticated:
            current = urlsplit(request.headers.get("HX-Current-URL", ""))
            page = current.path
            if current.query:
                page += f"?{current.query}"
            if not page or not url_has_allowed_host_and_scheme(page, {request.get_host()}):
                page = reverse("board")
            response = HttpResponse(status=401)
            response["HX-Redirect"] = redirect_to_login(page).url
            return response
        return protected(request, *args, **kwargs)

    return wrapper


def _filters(params):
    """Board filters from a query or form: project slug, waiting flag and item type (or None)."""
    project = params.get("project") or None
    waiting = True if params.get("waiting") == "1" else None
    item_type = params.get("type", "").strip() or None
    return project, waiting, item_type


def _filter_query(project=None, waiting=None, item_type=None):
    pairs = (("project", project), ("waiting", waiting and "1"), ("type", item_type))
    return urlencode({k: v for k, v in pairs if v})


def _service_error(exc):
    if isinstance(exc, services.NotFound):
        raise Http404(str(exc)) from exc
    return HttpResponseBadRequest(str(exc), content_type="text/plain; charset=utf-8")


def _safe_next(request, fallback):
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return fallback


@login_required
@require_GET
def board(request):
    project, waiting, item_type = _filters(request.GET)
    try:
        columns = services.board(project=project, waiting_for_me=waiting, type=item_type)
        current = services.get_project(project) if project else None
    except services.ServiceError as exc:
        return _service_error(exc)
    type_choices = [{"value": None, "label": "All"}] + [
        {"value": value, "label": label} for value, label in ItemType.choices
    ]
    for choice in type_choices:
        choice["query"] = _filter_query(project, waiting, choice["value"])
    return render(
        request,
        "backlog/board.html",
        {
            "columns": columns,
            "current_project": current,
            "waiting": bool(waiting),
            "current_type": item_type,
            "current_type_label": dict(ItemType.choices)[item_type] if item_type else "All",
            "type_choices": type_choices,
            "filter_query": _filter_query(project, waiting, item_type),
            "type_query": _filter_query(item_type=item_type),
            "sidebar": services.sidebar(),
            "board_url": request.get_full_path(),
        },
    )


@login_required
@require_GET
def done_rest(request):
    project, waiting, item_type = _filters(request.GET)
    try:
        items = services.done_rest(
            request.GET.get("from", ""), project=project, waiting_for_me=waiting, type=item_type
        )
    except services.ServiceError as exc:
        return _service_error(exc)
    return render(
        request,
        "backlog/_cards.html",
        {"items": items, "current_project": project},
    )


@login_required
@require_POST
def item_move(request, key):
    project, waiting, item_type = _filters(request.POST)
    try:
        services.move_item(key, request.POST.get("status", ""), request.POST.get("before") or None)
        counts = services.column_counts(project=project, waiting_for_me=waiting, type=item_type)
        current = services.get_project(project) if project else None
    except services.ServiceError as exc:
        return _service_error(exc)
    return render(
        request,
        "backlog/_counts.html",
        {
            "counts": counts,
            "sidebar": services.sidebar(),
            "current_project": current,
            "waiting": bool(waiting),
            "type_query": _filter_query(item_type=item_type),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def item_detail(request, key):
    try:
        item = services.get_item(key)
    except services.ServiceError as exc:
        return _service_error(exc)
    status = 200
    if request.method == "POST":
        # A POST to an old key is saved here: redirecting it would drop the edits.
        form = _edit_form(item, request.POST)
        if form.is_valid():
            changes = {name: form.cleaned_data[name] for name in form.changed_data}
            try:
                if changes:
                    item = services.update_item(item.key, **changes)
            except services.ServiceError as exc:
                form.add_error(None, str(exc))
            else:
                return redirect("item_detail", item.key)
        status = 400
    elif key.upper() != item.key:
        return redirect("item_detail", item.key)
    else:
        form = _edit_form(item)
    return render(
        request,
        "backlog/item_detail.html",
        {"item": item, "form": form, "note_form": NoteForm()},
        status=status,
    )


@login_required
@require_POST
def note_create(request, key):
    form = NoteForm(request.POST)
    form.is_valid()
    try:
        note = services.add_note(key, form.cleaned_data.get("text", ""), author=Author.ME)
    except services.ServiceError as exc:
        if isinstance(exc, services.NotFound):
            raise Http404(str(exc)) from exc
        form.add_error("text", str(exc))
        item = services.get_item(key)
        return render(
            request,
            "backlog/item_detail.html",
            {"item": item, "form": _edit_form(item), "note_form": form},
            status=400,
        )
    return redirect(reverse("item_detail", args=[note.item.key]) + "#notes")


def _edit_form(item, data=None):
    projects = services.list_projects()
    if item.project not in projects:
        projects.append(item.project)
    initial = {
        "title": item.title,
        "summary": item.summary,
        "status": item.status,
        "priority": item.priority,
        "waiting_for_me": item.waiting_for_me,
        "work_state": item.work_state,
        "project": item.project.slug,
    }
    return ItemEditForm(data, initial=initial, projects=projects)


@login_required
@require_http_methods(["GET", "POST"])
def item_create(request):
    projects = services.list_projects()
    next_url = _safe_next(request, reverse("board"))
    status = 200
    if request.method == "POST":
        form = ItemCreateForm(request.POST, projects=projects)
        if form.is_valid():
            try:
                services.add_item(source=Source.UI, **form.cleaned_data)
            except services.ServiceError as exc:
                form.add_error(None, str(exc))
            else:
                return redirect(next_url)
        status = 400
    else:
        form = ItemCreateForm(initial={"project": request.GET.get("project")}, projects=projects)
    return render(
        request,
        "backlog/item_new.html",
        {"form": form, "next": next_url},
        status=status,
    )


@login_required
@require_http_methods(["GET", "POST"])
def project_create(request):
    status = 200
    if request.method == "POST":
        form = ProjectCreateForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            try:
                project = services.create_project(
                    data["name"],
                    data["description"],
                    slug=data["slug"] or None,
                    color=data["color"],
                )
            except services.ServiceError as exc:
                form.add_error(None, str(exc))
            else:
                return redirect(f"{reverse('board')}?{urlencode({'project': project.slug})}")
        status = 400
    else:
        form = ProjectCreateForm()
    return render(request, "backlog/project_new.html", {"form": form}, status=status)


@login_required
@require_http_methods(["GET", "POST"])
def oauth_consent(request, request_id):
    """Let the user approve or deny an OAuth client (the claude.ai connector)."""
    pending = store.get_authorization_request(request_id)
    if pending is None:
        return render(request, "backlog/oauth_consent.html", {"pending": None}, status=404)
    if request.method == "POST":
        approve = request.POST.get("decision") == "approve"
        try:
            url = store.resolve_authorization_request(request_id, approve)
        except services.NotFound:
            return render(request, "backlog/oauth_consent.html", {"pending": None}, status=404)
        return HttpResponseRedirect(url)
    context = {
        "pending": pending,
        "client_name": pending.client.name or pending.client.client_id,
        "redirect_host": urlsplit(pending.params["redirect_uri"]).netloc,
        "known_app": store.known_app(pending.params["redirect_uri"]),
    }
    return render(request, "backlog/oauth_consent.html", context)
