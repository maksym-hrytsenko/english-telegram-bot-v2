"""The user the current piece of work is done for (SPEC.md 4.3).

Several people can use the bot at once. The Telegram layer binds the user who
sent an update before any handler runs (interfaces/telegram/context.py), and
the notification scheduler binds each user in turn. Everything that depends
on "who" without being told explicitly - the language of texts (`i18n.t`),
the language repositories return content in, per-user progress in the
grammar and terms repositories - reads it from here.

A ContextVar keeps it per thread: telebot runs handlers in a worker pool, and
every task is bound (and unbound) by itself, so one user's update never sees
another user's binding. Outside of any binding (scripts, tests, startup) there
is no current user and callers fall back to the first user of the database
(the owner, see core/common/storage/users.default_user_id).
"""

from contextlib import contextmanager
from contextvars import ContextVar

from core.common.models import User

_current: ContextVar[User | None] = ContextVar("current_user", default=None)


def get() -> User | None:
    return _current.get()


@contextmanager
def acting_as(user: User | None):
    token = _current.set(user)
    try:
        yield user
    finally:
        _current.reset(token)
