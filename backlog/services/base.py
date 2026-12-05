"""Service exceptions and the mutation decorator."""

import functools

from django.db import IntegrityError, transaction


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
