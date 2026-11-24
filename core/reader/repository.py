"""Lexi Reader link (SPEC.md 5.4): personal keys and book encounters.

The reading app authenticates with a key the user gets from /reader. Only
its SHA-256 is stored, one key per user: a new /reader replaces the old key.
"""

import hashlib
import secrets
from dataclasses import dataclass

from core.common.storage.db import Database


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class Encounter:
    word_id: int
    book: str | None
    sentence: str | None
    sentence_translation: str | None
    created_at: str


class ReaderRepository:
    def __init__(self, db: Database):
        self.db = db

    def issue_token(self, user_id: int) -> str:
        token = secrets.token_urlsafe(24)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM reader_tokens WHERE user_id = ?", (user_id,))
            conn.execute("INSERT INTO reader_tokens (token_hash, user_id) VALUES (?, ?)", (_hash(token), user_id))
            conn.commit()
        return token

    def revoke(self, user_id: int) -> bool:
        with self.db.connect() as conn:
            removed = conn.execute("DELETE FROM reader_tokens WHERE user_id = ?", (user_id,)).rowcount
            conn.commit()
        return removed > 0

    def is_connected(self, user_id: int) -> bool:
        with self.db.connect() as conn:
            return conn.execute("SELECT 1 FROM reader_tokens WHERE user_id = ?", (user_id,)).fetchone() is not None

    def user_id_for(self, token: str) -> int | None:
        if not token:
            return None
        with self.db.connect() as conn:
            row = conn.execute("SELECT user_id FROM reader_tokens WHERE token_hash = ?", (_hash(token),)).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE reader_tokens SET last_used_at = CURRENT_TIMESTAMP WHERE token_hash = ?", (_hash(token),))
            conn.commit()
        return row["user_id"]

    def record_encounter(self, user_id: int, word_id: int, book: str | None, sentence: str | None,
                         sentence_translation: str | None, source: str = "lexi-reader") -> bool:
        """Records that the user met the word in a book. The same sentence of
        the same book is recorded once: the app retries queued words, and a
        retry after a lost reply must not add a second encounter."""
        with self.db.connect() as conn:
            seen = conn.execute(
                "SELECT 1 FROM word_encounters WHERE user_id = ? AND word_id = ? AND book IS ? AND sentence IS ?",
                (user_id, word_id, book, sentence)).fetchone()
            if seen is not None:
                return False
            conn.execute(
                "INSERT INTO word_encounters (user_id, word_id, source, book, sentence, sentence_translation) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, word_id, source, book, sentence, sentence_translation),
            )
            conn.commit()
        return True

    def encounters(self, user_id: int, word_id: int) -> list[Encounter]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT word_id, book, sentence, sentence_translation, created_at FROM word_encounters "
                "WHERE user_id = ? AND word_id = ? ORDER BY id", (user_id, word_id)).fetchall()
        return [Encounter(**dict(r)) for r in rows]
