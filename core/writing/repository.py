import json
import random
from datetime import datetime
from pathlib import Path

from core.common import clock
from core.common.storage.db import Database
from core.writing.models import WritingReview, WritingSubmission

TOPICS_FILE = Path(__file__).resolve().parents[2] / "content" / "writing" / "topics.json"


def load_topics(path: Path = TOPICS_FILE) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class WritingRepository:
    def __init__(self, db: Database):
        self.db = db

    def save(
        self, user_id: int, kind: str, topic: str, target_words: list[str], text: str,
        word_count: int, review: WritingReview | None,
    ) -> int:
        payload = None
        if review is not None:
            payload = json.dumps(
                {
                    "scores": review.scores,
                    "summary": review.summary,
                    "errors": [e.__dict__ for e in review.errors],
                    "word_usage": [u.__dict__ for u in review.word_usage],
                    "corrected_text": review.corrected_text,
                },
                ensure_ascii=False,
            )
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO writing_submissions (user_id, kind, topic, target_words, text, word_count, "
                "score_total, level, review, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    user_id, kind, topic, json.dumps(target_words, ensure_ascii=False), text, word_count,
                    review.total if review else None, review.level if review else None, payload,
                    clock.now().isoformat(),
                ),
            )
            conn.commit()
            return cur.lastrowid

    def recent(self, user_id: int, limit: int = 5) -> list[WritingSubmission]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM writing_submissions WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit)
            ).fetchall()
        return [
            WritingSubmission(
                id=r["id"], kind=r["kind"], topic=r["topic"], word_count=r["word_count"],
                score_total=r["score_total"], level=r["level"], created_at=datetime.fromisoformat(r["created_at"]),
            )
            for r in rows
        ]

    def stats(self, user_id: int) -> tuple[int, float | None, int | None]:
        """(texts written, average score of the last 5 reviewed, best score)."""
        with self.db.connect() as conn:
            count = conn.execute(
                "SELECT COUNT(*) AS c FROM writing_submissions WHERE user_id = ?", (user_id,)
            ).fetchone()["c"]
            best = conn.execute(
                "SELECT MAX(score_total) AS m FROM writing_submissions WHERE user_id = ?", (user_id,)
            ).fetchone()["m"]
            last = conn.execute(
                "SELECT score_total FROM writing_submissions WHERE user_id = ? AND score_total IS NOT NULL "
                "ORDER BY id DESC LIMIT 5",
                (user_id,),
            ).fetchall()
        average = sum(r["score_total"] for r in last) / len(last) if last else None
        return count, average, best

    def used_topic_ids(self, user_id: int) -> set[str]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT topic FROM writing_submissions WHERE user_id = ? AND kind = 'topic'", (user_id,)
            ).fetchall()
        return {r["topic"] for r in rows}

    def pick_topic(self, user_id: int, topics: list[dict] | None = None) -> dict:
        """A topic not written about yet (all used -> any)."""
        topics = topics if topics is not None else load_topics()
        used = self.used_topic_ids(user_id)
        fresh = [t for t in topics if t["en"] not in used]
        return random.choice(fresh or topics)
