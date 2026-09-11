from datetime import datetime

from core.common.storage.db import Database
from core.game.models import GameStats


def _parse_datetime(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _row_to_stats(row) -> GameStats:
    return GameStats(
        user_id=row["user_id"],
        best_score=row["best_score"],
        total_rounds=row["total_rounds"],
        last_played_at=_parse_datetime(row["last_played_at"]),
    )


class GameRepository:
    def __init__(self, db: Database):
        self.db = db

    def get_stats(self, user_id: int) -> GameStats:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM game_stats WHERE user_id = ?", (user_id,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO game_stats (user_id, best_score, total_rounds) VALUES (?, 0, 0)",
                    (user_id,),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM game_stats WHERE user_id = ?", (user_id,)).fetchone()
            return _row_to_stats(row)

    def record_round(self, user_id: int, score: int, played_at: datetime) -> GameStats:
        self.get_stats(user_id)  # ensure a row exists
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE game_stats SET best_score = MAX(best_score, ?), "
                "total_rounds = total_rounds + 1, last_played_at = ? WHERE user_id = ?",
                (score, played_at.isoformat(), user_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM game_stats WHERE user_id = ?", (user_id,)).fetchone()
            return _row_to_stats(row)
