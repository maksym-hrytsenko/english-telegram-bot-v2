from core.common import current_user, i18n
from core.common.storage.db import Database
from core.common.storage.users import default_user_id


class UserScopedRepository:
    """Base of the repositories whose answers depend on "who is asking"
    (SPEC.md 4.3 / 5.1). The repositories are shared by all users of the bot
    process, so who that is is never stored on them - it is read from
    core/common/current_user on every call:

    - `lang`: the language content is returned in - the current user's;
    - `user_id`: whose progress is read and written - the current user, or
      the owner (first user) when nobody is bound (scripts, startup).

    Both can be pinned per instance (`lang=` / `user_id=` arguments, or by
    assigning `repo.lang`), which tests and scripts do."""

    def __init__(self, db: Database, lang: str | None = None, user_id: int | None = None):
        self.db = db
        self._lang = lang
        self._user_id = user_id

    @property
    def lang(self) -> str:
        return i18n.normalize(self._lang) if self._lang else i18n.current_language()

    @lang.setter
    def lang(self, value: str | None) -> None:
        self._lang = value

    @property
    def user_id(self) -> int:
        if self._user_id is not None:
            return self._user_id
        user = current_user.get()
        if user is not None:
            return user.id
        owner = default_user_id(self.db)
        if owner is None:
            raise LookupError("No users in the database yet")
        return owner

    @user_id.setter
    def user_id(self, value: int | None) -> None:
        self._user_id = value
