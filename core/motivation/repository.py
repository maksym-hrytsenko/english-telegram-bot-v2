from datetime import date, datetime

from core.common import clock
from core.common.storage.db import Database


class MotivationRepository:
    """Active days and awarded medals (tables `daily_activity`, `achievements`)."""

    def __init__(self, db: Database):
        self.db = db

    def record_activity(self, user_id: int, day: date | None = None) -> bool:
        """Marks `day` (default: today) active; True if it wasn't yet."""
        day = day or clock.today()
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO daily_activity (user_id, date, answers) VALUES (?, ?, 0)",
                (user_id, day.isoformat()),
            )
            first = cur.rowcount == 1
            conn.execute(
                "UPDATE daily_activity SET answers = answers + 1 WHERE user_id = ? AND date = ?",
                (user_id, day.isoformat()),
            )
            conn.commit()
        return first

    def active_days(self, user_id: int) -> set[date]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT date FROM daily_activity WHERE user_id = ?", (user_id,)).fetchall()
        return {date.fromisoformat(r["date"]) for r in rows}

    def is_active(self, user_id: int, day: date) -> bool:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM daily_activity WHERE user_id = ? AND date = ?", (user_id, day.isoformat())
            ).fetchone()
        return row is not None

    def awarded(self, user_id: int) -> dict[str, datetime]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT code, achieved_at FROM achievements WHERE user_id = ?", (user_id,)
            ).fetchall()
        return {r["code"]: datetime.fromisoformat(r["achieved_at"]) for r in rows}

    def award(self, user_id: int, code: str, when: datetime | None = None) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO achievements (user_id, code, achieved_at) VALUES (?, ?, ?)",
                (user_id, code, (when or clock.now()).isoformat()),
            )
            conn.commit()
        return cur.rowcount == 1
