from datetime import datetime

from core.common.storage.db import Database
from core.grammar.models import (
    MASTERY_STREAK,
    STATUS_LEARNING,
    STATUS_MASTERED,
    STATUS_NOT_STARTED,
    GrammarTopic,
)


def _parse_datetime(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _row_to_topic(row) -> GrammarTopic:
    return GrammarTopic(
        id=row["id"],
        title=row["title"],
        rule_text=row["rule_text"],
        examples=row["examples"],
        order_index=row["order_index"],
        status=row["status"],
        correct_streak=row["correct_streak"],
        last_practiced_at=_parse_datetime(row["last_practiced_at"]),
    )


class GrammarRepository:
    def __init__(self, db: Database):
        self.db = db

    def seed_if_empty(self, titles: list[str]) -> None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM grammar_topics").fetchone()
            if row["c"] > 0:
                return
            conn.executemany(
                "INSERT INTO grammar_topics (title, order_index) VALUES (?, ?)",
                [(title, idx) for idx, title in enumerate(titles, start=1)],
            )
            conn.commit()

    def get_topic(self, topic_id: int) -> GrammarTopic | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM grammar_topics WHERE id = ?", (topic_id,)).fetchone()
            return _row_to_topic(row) if row else None

    def get_current_topic(self) -> GrammarTopic | None:
        """The topic currently being learned, if any, else the next
        not-yet-started topic by curriculum order."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM grammar_topics WHERE status = ? ORDER BY order_index ASC LIMIT 1",
                (STATUS_LEARNING,),
            ).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM grammar_topics WHERE status = ? ORDER BY order_index ASC LIMIT 1",
                    (STATUS_NOT_STARTED,),
                ).fetchone()
            return _row_to_topic(row) if row else None

    def set_rule_cache(self, topic_id: int, rule_text: str, examples: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE grammar_topics SET rule_text = ?, examples = ? WHERE id = ?",
                (rule_text, examples, topic_id),
            )
            conn.commit()

    def record_attempt(
        self, topic_id: int, exercise_type: str, is_correct: bool, practiced_at: datetime
    ) -> GrammarTopic:
        """Logs the attempt and updates the topic's mastery streak/status:
        correct -> streak+1 (mastered at 5); wrong -> streak resets to 0 and
        status drops back to learning."""
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO grammar_attempts (topic_id, exercise_type, is_correct) VALUES (?, ?, ?)",
                (topic_id, exercise_type, int(is_correct)),
            )
            row = conn.execute("SELECT correct_streak FROM grammar_topics WHERE id = ?", (topic_id,)).fetchone()
            if is_correct:
                new_streak = row["correct_streak"] + 1
                new_status = STATUS_MASTERED if new_streak >= MASTERY_STREAK else STATUS_LEARNING
            else:
                new_streak = 0
                new_status = STATUS_LEARNING
            conn.execute(
                "UPDATE grammar_topics SET correct_streak = ?, status = ?, last_practiced_at = ? "
                "WHERE id = ?",
                (new_streak, new_status, practiced_at.isoformat(), topic_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM grammar_topics WHERE id = ?", (topic_id,)).fetchone()
            return _row_to_topic(row)

    def counts_by_status(self) -> dict[str, int]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS c FROM grammar_topics GROUP BY status"
            ).fetchall()
            return {r["status"]: r["c"] for r in rows}
