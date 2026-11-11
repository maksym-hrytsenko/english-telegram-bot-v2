from core.common.models import User
from core.common.storage.db import Database

_PLACEHOLDER_TELEGRAM_ID = 0


def get_or_create_singleton_user(db: Database, telegram_id: int | None) -> User:
    """This is a single-user application: there is always exactly one row in
    `users`. `telegram_id` is known once ALLOWED_TELEGRAM_USER_ID is configured;
    until then a placeholder is used so other tables can already reference the
    user. Once the real id is known it is backfilled onto the existing row so
    previously imported data stays attached to the same user.
    """
    resolved_id = telegram_id if telegram_id is not None else _PLACEHOLDER_TELEGRAM_ID
    with db.connect() as conn:
        row = conn.execute("SELECT id, telegram_id, language FROM users LIMIT 1").fetchone()
        if row is None:
            cur = conn.execute(
                "INSERT INTO users (telegram_id) VALUES (?)", (resolved_id,)
            )
            conn.commit()
            return User(id=cur.lastrowid, telegram_id=resolved_id)

        if telegram_id is not None and row["telegram_id"] != telegram_id:
            conn.execute(
                "UPDATE users SET telegram_id = ? WHERE id = ?",
                (telegram_id, row["id"]),
            )
            conn.commit()
            return User(id=row["id"], telegram_id=telegram_id, language=row["language"])

        return User(id=row["id"], telegram_id=row["telegram_id"], language=row["language"])


def set_language(db: Database, user_id: int, language: str) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE users SET language = ? WHERE id = ?", (language, user_id))
        conn.commit()
