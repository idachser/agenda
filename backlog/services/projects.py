"""Project services."""

from django.db.models import Case, IntegerField, Value, When
from django.utils.text import slugify

from backlog.models import INBOX_SLUG, Project
from backlog.services.base import InvalidInput, NotFound, mutation
from backlog.services.validation import _bool, _text, _validate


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


INBOX_FIRST = Case(
    When(slug=INBOX_SLUG, then=Value(0)), default=Value(1), output_field=IntegerField()
)


def list_projects(include_archived=False):
    """Projects by name, the Inbox first."""
    projects = Project.objects.alias(inbox_first=INBOX_FIRST).order_by("inbox_first", "name")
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
