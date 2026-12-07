from core.common.models import User
from core.common.storage.db import Database

_PLACEHOLDER_TELEGRAM_ID = 0
_COLUMNS = "id, telegram_id, language, word_levels"


def _row_to_user(row) -> User:
    return User(id=row["id"], telegram_id=row["telegram_id"], language=row["language"], word_levels=row["word_levels"])


def get_or_create_singleton_user(db: Database, telegram_id: int | None) -> User:
    """The owner: the first row of `users`. `telegram_id` is known once
    ALLOWED_TELEGRAM_USER_ID is configured; until then a placeholder is used
    so other tables can already reference the user. Once the real id is
    known it is backfilled onto the existing row so previously imported data
    stays attached to the same user. Other users get their own rows via
    get_or_create_user (SPEC.md 4.3)."""
    resolved_id = telegram_id if telegram_id is not None else _PLACEHOLDER_TELEGRAM_ID
    with db.connect() as conn:
        row = conn.execute(f"SELECT {_COLUMNS} FROM users ORDER BY id LIMIT 1").fetchone()
        if row is None:
            cur = conn.execute("INSERT INTO users (telegram_id) VALUES (?)", (resolved_id,))
            conn.commit()
            return User(id=cur.lastrowid, telegram_id=resolved_id)

        if telegram_id is not None and row["telegram_id"] != telegram_id:
            conn.execute("UPDATE users SET telegram_id = ? WHERE id = ?", (telegram_id, row["id"]))
            conn.commit()
            return User(id=row["id"], telegram_id=telegram_id, language=row["language"], word_levels=row["word_levels"])

        return _row_to_user(row)


def get_or_create_user(db: Database, telegram_id: int, name: str | None = None) -> User:
    """The user with this Telegram id; created (language not chosen yet) on
    their first message. The stored name follows the Telegram one (the
    owner's row starts without any)."""
    with db.connect() as conn:
        row = conn.execute(f"SELECT {_COLUMNS}, name FROM users WHERE telegram_id = ?", (telegram_id,)).fetchone()
        if row is not None:
            if name and row["name"] != name:
                conn.execute("UPDATE users SET name = ? WHERE id = ?", (name, row["id"]))
                conn.commit()
            return _row_to_user(row)
        # two first updates of a new user can arrive in parallel: whoever
        # inserts second just reads the row back
        conn.execute("INSERT OR IGNORE INTO users (telegram_id, name) VALUES (?, ?)", (telegram_id, name))
        conn.commit()
        row = conn.execute(f"SELECT {_COLUMNS} FROM users WHERE telegram_id = ?", (telegram_id,)).fetchone()
        return _row_to_user(row)


def find_user(db: Database, telegram_id: int) -> User | None:
    with db.connect() as conn:
        row = conn.execute(f"SELECT {_COLUMNS} FROM users WHERE telegram_id = ?", (telegram_id,)).fetchone()
    return _row_to_user(row) if row else None


def list_users(db: Database) -> list[User]:
    """Every user who has a real Telegram id (not the placeholder)."""
    with db.connect() as conn:
        rows = conn.execute(f"SELECT {_COLUMNS} FROM users WHERE telegram_id != ? ORDER BY id",
                            (_PLACEHOLDER_TELEGRAM_ID,)).fetchall()
    return [_row_to_user(r) for r in rows]


def default_user_id(db: Database) -> int | None:
    """The owner (first user) - who "the user" is when no user is bound
    (scripts, startup, single-user tests)."""
    with db.connect() as conn:
        row = conn.execute("SELECT MIN(id) AS id FROM users").fetchone()
    return row["id"]


def set_language(db: Database, user_id: int, language: str) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE users SET language = ? WHERE id = ?", (language, user_id))
        conn.commit()


def set_word_levels(db: Database, user_id: int, word_levels: str | None) -> None:
    """The CEFR levels of new words (core/vocab/levels.py); None = all."""
    with db.connect() as conn:
        conn.execute("UPDATE users SET word_levels = ? WHERE id = ?", (word_levels, user_id))
        conn.commit()


# --- access (SPEC.md 4.3) ---------------------------------------------------------


def is_allowed(db: Database, telegram_id: int) -> bool:
    with db.connect() as conn:
        return conn.execute("SELECT 1 FROM allowed_users WHERE telegram_id = ?", (telegram_id,)).fetchone() is not None


def allow(db: Database, telegram_id: int, name: str | None = None) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO allowed_users (telegram_id, name) VALUES (?, ?) "
            "ON CONFLICT(telegram_id) DO UPDATE SET name = COALESCE(excluded.name, name)",
            (telegram_id, name),
        )
        conn.commit()


def disallow(db: Database, telegram_id: int) -> None:
    """Access only: the user's progress stays in the database."""
    with db.connect() as conn:
        conn.execute("DELETE FROM allowed_users WHERE telegram_id = ?", (telegram_id,))
        conn.commit()


def allowed_list(db: Database) -> list[tuple[int, str | None]]:
    with db.connect() as conn:
        rows = conn.execute("SELECT telegram_id, name FROM allowed_users ORDER BY added_at").fetchall()
    return [(r["telegram_id"], r["name"]) for r in rows]
