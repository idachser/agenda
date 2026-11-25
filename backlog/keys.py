import re
from collections.abc import Callable

PREFIX_BASE_LENGTH = 6
PREFIX_MAX_LENGTH = 8
FALLBACK_PREFIX = "P"


def _letters(text: str) -> str:
    return "".join(ch for ch in text if ch.isascii() and ch.isalpha()).upper()


def derive_key_prefix(slug: str, is_taken: Callable[[str], bool]) -> str:
    base = _letters(re.split(r"[-_]", slug)[-1]) or _letters(slug) or FALLBACK_PREFIX
    base = base[:PREFIX_BASE_LENGTH]
    if not is_taken(base):
        return base
    counter = 2
    while True:
        suffix = str(counter)
        candidate = base[: PREFIX_MAX_LENGTH - len(suffix)] + suffix
        if not is_taken(candidate):
            return candidate
        counter += 1
