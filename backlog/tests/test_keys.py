import pytest

from backlog.keys import PREFIX_MAX_LENGTH, derive_key_prefix


def never_taken(prefix):
    return False


@pytest.mark.parametrize(
    ("slug", "expected"),
    [
        ("django-blog", "BLOG"),
        ("django_blog", "BLOG"),
        ("agenda", "AGENDA"),
        ("my-backlogsystem", "BACKLO"),
        ("project-2024", "PROJEC"),
        ("blog-v2", "V"),
        ("2024", "P"),
    ],
)
def test_derive_key_prefix(slug, expected):
    assert derive_key_prefix(slug, never_taken) == expected


def test_collision_appends_counter():
    taken = {"BLOG", "BLOG2"}
    assert derive_key_prefix("django-blog", taken.__contains__) == "BLOG3"


def test_collision_suffix_keeps_max_length():
    taken = {"AGENDA"} | {f"AGENDA{n}" for n in range(2, 100)}
    prefix = derive_key_prefix("agenda", taken.__contains__)
    assert prefix == "AGEND100"
    assert len(prefix) <= PREFIX_MAX_LENGTH
