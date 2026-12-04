import re

from django.utils.functional import SimpleLazyObject

from backlog.models import Project

NEVER = re.compile(r"(?!)")


def _build_pattern():
    prefixes = sorted(Project.objects.values_list("key_prefix", flat=True), key=len, reverse=True)
    if not prefixes:
        return NEVER
    alternatives = "|".join(re.escape(prefix) for prefix in prefixes)
    return re.compile(rf"(?<![A-Za-z0-9_-])((?:{alternatives})-[0-9]+)(?![A-Za-z0-9_-])")


def key_pattern(request):
    """Item keys of existing projects, built on first use so pages without keys cost no query."""
    return {"key_pattern": SimpleLazyObject(_build_pattern)}
