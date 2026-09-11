import json
from datetime import date, datetime, timedelta

from core.common.storage.db import Database
from core.vocab.models import STATUS_LEARNING, STATUS_NEW, STATUS_REVIEW, Session, Word


def _parse_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _parse_datetime(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _row_to_word(row) -> Word:
    return Word(
        id=row["id"],
        user_id=row["user_id"],
        english=row["english"],
        translation=row["translation"],
        example=row["example"],
        status=row["status"],
        interval=row["interval"],
        ease_factor=row["ease_factor"],
        repetitions=row["repetitions"],
        due_date=_parse_date(row["due_date"]),
        last_reviewed_at=_parse_datetime(row["last_reviewed_at"]),
        created_at=_parse_datetime(row["created_at"]),
    )


def _row_to_session(row) -> Session:
    return Session(
        id=row["id"],
        user_id=row["user_id"],
        date=_parse_date(row["date"]),
        new_word_ids=json.loads(row["new_word_ids"]),
        review_word_ids=json.loads(row["review_word_ids"]),
        stage=row["stage"],
        completed_at=_parse_datetime(row["completed_at"]),
    )


class VocabRepository:
    def __init__(self, db: Database):
        self.db = db

    # --- words: lookup ----------------------------------------------------

    def word_exists(self, user_id: int, english: str) -> bool:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM words WHERE user_id = ? AND english = ? COLLATE NOCASE",
                (user_id, english.strip()),
            ).fetchone()
            return row is not None

    def get_word(self, word_id: int) -> Word | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM words WHERE id = ?", (word_id,)).fetchone()
            return _row_to_word(row) if row else None

    def get_words_by_ids(self, word_ids: list[int]) -> list[Word]:
        if not word_ids:
            return []
        with self.db.connect() as conn:
            placeholders = ",".join("?" for _ in word_ids)
            rows = conn.execute(
                f"SELECT * FROM words WHERE id IN ({placeholders})", word_ids
            ).fetchall()
        by_id = {row["id"]: _row_to_word(row) for row in rows}
        return [by_id[wid] for wid in word_ids if wid in by_id]

    def count_words(self, user_id: int) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM words WHERE user_id = ?", (user_id,)
            ).fetchone()
            return row["c"]

    # --- words: creation / mutation ----------------------------------------

    def add_word(self, user_id: int, english: str, translation: str, example: str | None = None) -> Word:
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO words (user_id, english, translation, example, status) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_id, english.strip(), translation.strip(), example, STATUS_NEW),
            )
            word_id = cur.lastrowid
            conn.commit()
            row = conn.execute("SELECT * FROM words WHERE id = ?", (word_id,)).fetchone()
            return _row_to_word(row)

    def set_example(self, word_id: int, example: str) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE words SET example = ? WHERE id = ?", (example, word_id))
            conn.commit()

    def update_srs_fields(
        self,
        word_id: int,
        *,
        interval: int,
        ease_factor: float,
        repetitions: int,
        due_date: date,
        status: str,
        last_reviewed_at: datetime,
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE words SET interval = ?, ease_factor = ?, repetitions = ?, "
                "due_date = ?, status = ?, last_reviewed_at = ? WHERE id = ?",
                (
                    interval,
                    ease_factor,
                    repetitions,
                    due_date.isoformat(),
                    status,
                    last_reviewed_at.isoformat(),
                    word_id,
                ),
            )
            conn.commit()

    # --- words: session pool selection --------------------------------------

    def get_new_words(self, user_id: int, exclude_ids: set[int], limit: int) -> list[Word]:
        if limit <= 0:
            return []
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM words WHERE user_id = ? AND status = ? ORDER BY id ASC",
                (user_id, STATUS_NEW),
            ).fetchall()
        words = [_row_to_word(r) for r in rows if r["id"] not in exclude_ids]
        return words[:limit]

    def get_due_words(self, user_id: int, today: date, limit: int) -> list[Word]:
        if limit <= 0:
            return []
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM words WHERE user_id = ? AND status IN (?, ?) "
                "AND due_date <= ? ORDER BY ease_factor ASC, due_date ASC LIMIT ?",
                (user_id, STATUS_LEARNING, STATUS_REVIEW, today.isoformat(), limit),
            ).fetchall()
            return [_row_to_word(r) for r in rows]

    def get_upcoming_words(self, user_id: int, exclude_ids: set[int], limit: int) -> list[Word]:
        if limit <= 0:
            return []
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM words WHERE user_id = ? AND status IN (?, ?) "
                "ORDER BY due_date ASC LIMIT ?",
                (user_id, STATUS_LEARNING, STATUS_REVIEW, limit + len(exclude_ids)),
            ).fetchall()
        words = [_row_to_word(r) for r in rows if r["id"] not in exclude_ids]
        return words[:limit]

    # --- words: exercises helpers --------------------------------------

    def get_random_translations(self, user_id: int, exclude_word_id: int, exclude_translation: str, limit: int = 3) -> list[str]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT translation FROM words WHERE user_id = ? AND id != ? "
                "AND translation != ? COLLATE NOCASE ORDER BY RANDOM() LIMIT ?",
                (user_id, exclude_word_id, exclude_translation, limit),
            ).fetchall()
            return [r["translation"] for r in rows]

    def get_random_word(self, user_id: int) -> Word | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM words WHERE user_id = ? ORDER BY RANDOM() LIMIT 1",
                (user_id,),
            ).fetchone()
            return _row_to_word(row) if row else None

    def get_random_words(self, user_id: int, limit: int) -> list[Word]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM words WHERE user_id = ? ORDER BY RANDOM() LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return [_row_to_word(r) for r in rows]

    # --- review logs / stats --------------------------------------------

    def log_review(self, word_id: int, session_date: date, exercise_type: str, quality: int) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO review_logs (word_id, session_date, exercise_type, quality) "
                "VALUES (?, ?, ?, ?)",
                (word_id, session_date.isoformat(), exercise_type, quality),
            )
            conn.commit()

    def counts_by_status(self, user_id: int) -> dict[str, int]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS c FROM words WHERE user_id = ? GROUP BY status",
                (user_id,),
            ).fetchall()
            return {r["status"]: r["c"] for r in rows}

    def count_due(self, user_id: int, target_date: date) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM words WHERE user_id = ? AND status IN (?, ?) "
                "AND due_date <= ?",
                (user_id, STATUS_LEARNING, STATUS_REVIEW, target_date.isoformat()),
            ).fetchone()
            return row["c"]

    def recent_accuracy(self, user_id: int, last_n: int) -> float | None:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT review_logs.quality AS quality FROM review_logs "
                "JOIN words ON words.id = review_logs.word_id "
                "WHERE words.user_id = ? ORDER BY review_logs.created_at DESC LIMIT ?",
                (user_id, last_n),
            ).fetchall()
        if not rows:
            return None
        correct = sum(1 for r in rows if r["quality"] >= 3)
        return correct / len(rows)

    def current_streak_days(self, user_id: int, today: date) -> int:
        """Consecutive completed daily sessions, ending today or yesterday
        (so a streak survives until today's session is actually missed)."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT date FROM sessions WHERE user_id = ? AND completed_at IS NOT NULL",
                (user_id,),
            ).fetchall()
        completed_dates = {_parse_date(r["date"]) for r in rows}
        if not completed_dates:
            return 0
        cursor = today if today in completed_dates else today - timedelta(days=1)
        streak = 0
        while cursor in completed_dates:
            streak += 1
            cursor -= timedelta(days=1)
        return streak

    # --- sessions ---------------------------------------------------------

    def get_session_by_date(self, user_id: int, d: date) -> Session | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE user_id = ? AND date = ?",
                (user_id, d.isoformat()),
            ).fetchone()
            return _row_to_session(row) if row else None

    def create_session(
        self,
        user_id: int,
        d: date,
        new_word_ids: list[int],
        review_word_ids: list[int],
        stage: str,
    ) -> Session:
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO sessions (user_id, date, new_word_ids, review_word_ids, stage) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    user_id,
                    d.isoformat(),
                    json.dumps(new_word_ids),
                    json.dumps(review_word_ids),
                    stage,
                ),
            )
            session_id = cur.lastrowid
            conn.commit()
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            return _row_to_session(row)

    def update_stage(self, session_id: int, stage: str) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE sessions SET stage = ? WHERE id = ?", (stage, session_id))
            conn.commit()

    def mark_completed(self, session_id: int, completed_at: datetime) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE sessions SET completed_at = ? WHERE id = ?",
                (completed_at.isoformat(), session_id),
            )
            conn.commit()
