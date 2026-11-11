import json
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from core.common.i18n import DEFAULT_LANGUAGE, pick
from core.common.storage.db import Database
from core.grammar.models import (
    STATUS_COMPLETED,
    STATUS_LEARNING,
    STATUS_NOT_STARTED,
    GrammarExercise,
    GrammarTopic,
    TheoryBlock,
)

if TYPE_CHECKING:
    from core.grammar.content import UnitContent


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
        content_version=row["content_version"],
        completed_at=_parse_datetime(row["completed_at"]),
    )


def _row_to_exercise(row) -> GrammarExercise:
    return GrammarExercise(
        ref=row["ref"],
        exercise_type=row["exercise_type"],
        prompt=row["prompt"],
        answers=json.loads(row["answers"]) if row["answers"] else [],
        explanation=row["explanation"],
        options=json.loads(row["options"]) if row["options"] else None,
        correct_index=row["correct_index"],
        prompt_uk=row["prompt_uk"],
        explanation_uk=row["explanation_uk"],
        **_matching_fields(row["matching"]),
    )


def _matching_fields(raw: str | None) -> dict:
    if not raw:
        return {}
    data = json.loads(raw)
    return {
        "items": data["items"],
        "item_start": data["item_start"],
        "items_uk": data.get("items_uk"),
        "options_uk": data.get("options_uk"),
    }


def _matching_json(ex: GrammarExercise) -> str | None:
    if ex.items is None:
        return None
    data = {"items": ex.items, "item_start": ex.item_start, "items_uk": ex.items_uk, "options_uk": ex.options_uk}
    return json.dumps(data, ensure_ascii=False)


def _load_queue(conn, topic_id: int) -> list[str] | None:
    row = conn.execute("SELECT repeat_queue FROM grammar_topics WHERE id = ?", (topic_id,)).fetchone()
    return json.loads(row["repeat_queue"]) if row and row["repeat_queue"] else None


def _store_queue(conn, topic_id: int, queue: list[str] | None) -> None:
    value = json.dumps(queue, ensure_ascii=False) if queue else None
    conn.execute("UPDATE grammar_topics SET repeat_queue = ? WHERE id = ?", (value, topic_id))


@dataclass
class ExerciseResult:
    """The latest answer to one exercise."""

    exercise: GrammarExercise
    is_correct: bool
    given_answer: str | None  # None: "не знаю"


class GrammarRepository:
    def __init__(self, db: Database, lang: str = DEFAULT_LANGUAGE):
        self.db = db
        self.lang = lang  # language the *_uk fields are returned in (SPEC.md 5.1)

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

    def get_topic_by_unit(self, unit: int) -> GrammarTopic | None:
        """The topic for curriculum unit `unit` (its order_index)."""
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM grammar_topics WHERE order_index = ?", (unit,)).fetchone()
            return _row_to_topic(row) if row else None

    def list_topics(self) -> list[GrammarTopic]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM grammar_topics ORDER BY order_index").fetchall()
            return [_row_to_topic(r) for r in rows]

    # ------------------------------------------------------------------
    # the study plan: review queue first, then the curriculum in order
    # ------------------------------------------------------------------

    def add_to_review(self, topic_id: int) -> None:
        """Puts the topic at the front of the plan (moved there if already queued)."""
        with self.db.connect() as conn:
            conn.execute("DELETE FROM grammar_review_queue WHERE topic_id = ?", (topic_id,))
            conn.execute("INSERT INTO grammar_review_queue (topic_id) VALUES (?)", (topic_id,))
            conn.commit()

    def remove_from_review(self, topic_id: int) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM grammar_review_queue WHERE topic_id = ?", (topic_id,))
            conn.commit()

    def review_queue(self) -> list[int]:
        """Topic ids queued for review, front of the plan first."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT topic_id FROM grammar_review_queue ORDER BY id DESC").fetchall()
            return [r["topic_id"] for r in rows]

    def next_program_topic(self) -> GrammarTopic | None:
        """What "go by the programme" opens: the front of the review queue,
        else the first unit (by curriculum order) not marked learned yet."""
        queue = self.review_queue()
        if queue:
            return self.get_topic(queue[0])
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM grammar_topics WHERE status != ? ORDER BY order_index LIMIT 1", (STATUS_COMPLETED,)
            ).fetchone()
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
        self,
        topic_id: int,
        exercise_type: str,
        is_correct: bool,
        practiced_at: datetime,
        exercise_ref: str | None = None,
        given_answer: str | None = None,
    ) -> GrammarTopic:
        """Logs the attempt and marks the topic as being learned. It never
        completes a topic - that is the user's explicit choice (complete_topic),
        not a function of how many answers were right. `exercise_ref` is set
        for curated exercises (None for AI-generated ones); an answered ref
        also leaves the repeat pass, if one is running. `given_answer` is None
        when the user gave up ("не знаю")."""
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO grammar_attempts (topic_id, exercise_type, is_correct, exercise_ref, given_answer) "
                "VALUES (?, ?, ?, ?, ?)",
                (topic_id, exercise_type, int(is_correct), exercise_ref, given_answer),
            )
            queue = _load_queue(conn, topic_id)
            if queue is not None and exercise_ref in queue:
                queue.remove(exercise_ref)
                _store_queue(conn, topic_id, queue or None)
            conn.execute(
                "UPDATE grammar_topics SET status = CASE WHEN status = ? THEN status ELSE ? END, "
                "last_practiced_at = ? WHERE id = ?",
                (STATUS_COMPLETED, STATUS_LEARNING, practiced_at.isoformat(), topic_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM grammar_topics WHERE id = ?", (topic_id,)).fetchone()
            return _row_to_topic(row)

    def complete_topic(self, topic_id: int, completed_at: datetime) -> GrammarTopic:
        """The user confirms the unit is finished; the curriculum moves on."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE grammar_topics SET status = ?, completed_at = ? WHERE id = ?",
                (STATUS_COMPLETED, completed_at.isoformat(), topic_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM grammar_topics WHERE id = ?", (topic_id,)).fetchone()
            return _row_to_topic(row)

    def can_complete(self, topic_id: int) -> bool:
        """A curated unit can be completed once every one of its exercises has
        been answered at least once (right or wrong). A topic without curated
        content has no fixed set of exercises, so it needs at least one attempt."""
        with self.db.connect() as conn:
            total = conn.execute(
                "SELECT COUNT(*) AS c FROM grammar_exercises WHERE topic_id = ?", (topic_id,)
            ).fetchone()["c"]
            if total == 0:
                attempts = conn.execute(
                    "SELECT COUNT(*) AS c FROM grammar_attempts WHERE topic_id = ?", (topic_id,)
                ).fetchone()["c"]
                return attempts > 0
        return len(self.attempted_refs(topic_id)) >= total

    def counts_by_status(self) -> dict[str, int]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS c FROM grammar_topics GROUP BY status"
            ).fetchall()
            return {r["status"]: r["c"] for r in rows}

    # ------------------------------------------------------------------
    # curated content (see core/grammar/content.py)
    # ------------------------------------------------------------------

    def apply_unit_content(self, content: "UnitContent") -> bool:
        """Stores a unit's theory + exercises on the topic whose order_index is
        the unit number. No-op (returns False) when the topic doesn't exist or
        already holds this content version. Attempts and progress are never
        touched, so re-loading a corrected file keeps the user's history."""
        with self.db.connect() as conn:
            topic = conn.execute(
                "SELECT id, content_version FROM grammar_topics WHERE order_index = ?", (content.unit,)
            ).fetchone()
            if topic is None or topic["content_version"] == content.version:
                return False
            topic_id = topic["id"]
            conn.execute("DELETE FROM grammar_theory WHERE topic_id = ?", (topic_id,))
            conn.execute("DELETE FROM grammar_exercises WHERE topic_id = ?", (topic_id,))
            conn.executemany(
                "INSERT INTO grammar_theory (topic_id, order_index, title, body, title_uk, body_uk) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (topic_id, i, block.title, block.body, block.title_uk, block.body_uk)
                    for i, block in enumerate(content.theory, start=1)
                ],
            )
            conn.executemany(
                "INSERT INTO grammar_exercises (topic_id, ref, order_index, exercise_type, prompt, "
                "options, correct_index, answers, explanation, prompt_uk, explanation_uk, matching) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        topic_id,
                        ex.ref,
                        i,
                        ex.exercise_type,
                        ex.prompt,
                        json.dumps(ex.options, ensure_ascii=False) if ex.options else None,
                        ex.correct_index,
                        json.dumps(ex.answers, ensure_ascii=False),
                        ex.explanation,
                        ex.prompt_uk,
                        ex.explanation_uk,
                        _matching_json(ex),
                    )
                    for i, ex in enumerate(content.exercises, start=1)
                ],
            )
            conn.execute(
                "UPDATE grammar_topics SET content_version = ? WHERE id = ?", (content.version, topic_id)
            )
            conn.commit()
            return True

    def has_content(self, topic_id: int) -> bool:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM grammar_exercises WHERE topic_id = ?", (topic_id,)
            ).fetchone()
            return row["c"] > 0

    def get_theory(self, topic_id: int) -> list[TheoryBlock]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT order_index, title, body, title_uk, body_uk, translations FROM grammar_theory "
                "WHERE topic_id = ? ORDER BY order_index",
                (topic_id,),
            ).fetchall()
        blocks = []
        for r in rows:
            other = self._translation(r["translations"])
            key = f"unit topic {topic_id} theory {r['order_index']}"
            blocks.append(
                TheoryBlock(
                    title=r["title"],
                    body=r["body"],
                    title_uk=self._pick(r["title_uk"], other.get("title"), key),
                    body_uk=self._pick(r["body_uk"], other.get("body"), key),
                )
            )
        return blocks

    # --- other languages ------------------------------------------------------

    def _translation(self, raw: str | None) -> dict:
        if self.lang == DEFAULT_LANGUAGE or not raw:
            return {}
        return json.loads(raw).get(self.lang) or {}

    def _pick(self, uk, other, key: str):
        if self.lang == DEFAULT_LANGUAGE or uk is None:
            return uk
        return pick({DEFAULT_LANGUAGE: uk, self.lang: other}, self.lang, "grammar", key)

    def _localize_exercise(self, row) -> GrammarExercise:
        ex = _row_to_exercise(row)
        if self.lang == DEFAULT_LANGUAGE:
            return ex
        other = self._translation(row["translations"])
        key = f"grammar exercise {ex.ref}"
        ex.prompt_uk = self._pick(ex.prompt_uk, other.get("prompt"), key)
        ex.explanation_uk = self._pick(ex.explanation_uk, other.get("explanation"), key)
        ex.items_uk = self._pick(ex.items_uk, other.get("items"), key)
        ex.options_uk = self._pick(ex.options_uk, other.get("options"), key)
        return ex

    def sync_translations(self, unit: int, lang: str, theory: list[dict], exercises: dict[str, dict]) -> int:
        """Stores `lang` versions of a unit's texts (content/translations/<lang>/grammar):
        `theory` - per block in order {"title", "body"}; `exercises` - by ref
        {"prompt", "explanation", "items", "options"}. Returns rows changed."""
        changed = 0
        with self.db.connect() as conn:
            topic = conn.execute("SELECT id FROM grammar_topics WHERE order_index = ?", (unit,)).fetchone()
            if topic is None:
                return 0
            rows = conn.execute(
                "SELECT id, order_index, translations FROM grammar_theory WHERE topic_id = ?", (topic["id"],)
            ).fetchall()
            for r in rows:
                i = r["order_index"] - 1
                if i < len(theory):
                    changed += self._merge(conn, "grammar_theory", r, lang, theory[i])
            rows = conn.execute(
                "SELECT id, ref, translations FROM grammar_exercises WHERE topic_id = ?", (topic["id"],)
            ).fetchall()
            for r in rows:
                if r["ref"] in exercises:
                    changed += self._merge(conn, "grammar_exercises", r, lang, exercises[r["ref"]])
            conn.commit()
        return changed

    @staticmethod
    def _merge(conn, table: str, row, lang: str, values: dict) -> int:
        current = json.loads(row["translations"]) if row["translations"] else {}
        clean = {k: v for k, v in values.items() if v}
        if current.get(lang) == clean:
            return 0
        current[lang] = clean
        conn.execute(
            f"UPDATE {table} SET translations = ? WHERE id = ?", (json.dumps(current, ensure_ascii=False), row["id"])
        )
        return 1

    def get_exercises(self, topic_id: int) -> list[GrammarExercise]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM grammar_exercises WHERE topic_id = ? ORDER BY order_index", (topic_id,)
            ).fetchall()
            return [self._localize_exercise(r) for r in rows]

    def get_exercise(self, topic_id: int, ref: str) -> GrammarExercise | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM grammar_exercises WHERE topic_id = ? AND ref = ?", (topic_id, ref)
            ).fetchone()
            return self._localize_exercise(row) if row else None

    def solved_refs(self, topic_id: int) -> set[str]:
        """Refs of the topic's current curated exercises answered correctly at least
        once (attempts on refs dropped by a later content version don't count)."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT exercise_ref FROM grammar_attempts "
                "WHERE topic_id = ? AND is_correct = 1 AND exercise_ref IN "
                "(SELECT ref FROM grammar_exercises WHERE topic_id = ?)",
                (topic_id, topic_id),
            ).fetchall()
            return {r["exercise_ref"] for r in rows}

    def attempted_refs(self, topic_id: int) -> set[str]:
        """Refs of the topic's current curated exercises answered at least once, right or wrong."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT exercise_ref FROM grammar_attempts "
                "WHERE topic_id = ? AND exercise_ref IN "
                "(SELECT ref FROM grammar_exercises WHERE topic_id = ?)",
                (topic_id, topic_id),
            ).fetchall()
            return {r["exercise_ref"] for r in rows}

    def start_repeat(self, topic_id: int, refs: list[str]) -> None:
        """Starts a repeat pass over `refs` (kept in content-file order)."""
        order = [e.ref for e in self.get_exercises(topic_id)]
        queue = [ref for ref in order if ref in set(refs)]
        with self.db.connect() as conn:
            _store_queue(conn, topic_id, queue or None)
            conn.commit()

    def repeat_queue(self, topic_id: int) -> list[str] | None:
        with self.db.connect() as conn:
            return _load_queue(conn, topic_id)

    def latest_results(self, topic_id: int) -> list[ExerciseResult]:
        """The latest answer to each of the unit's exercises that has been
        answered, in content-file order."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT exercise_ref, is_correct, given_answer FROM grammar_attempts "
                "WHERE topic_id = ? AND exercise_ref IS NOT NULL ORDER BY id",
                (topic_id,),
            ).fetchall()
        latest = {r["exercise_ref"]: r for r in rows}
        return [
            ExerciseResult(
                exercise=e, is_correct=bool(latest[e.ref]["is_correct"]), given_answer=latest[e.ref]["given_answer"]
            )
            for e in self.get_exercises(topic_id)
            if e.ref in latest
        ]

    def pick_exercise(self, topic_id: int) -> GrammarExercise | None:
        """Next exercise of the current pass through the unit: during a repeat
        pass (start_repeat) the next ref of its queue; otherwise the first
        exercise not answered yet, in content-file order. None when the pass is
        over - every exercise answered and no repeat running - which is when
        the unit summary is due."""
        exercises = self.get_exercises(topic_id)
        by_ref = {e.ref: e for e in exercises}
        queue = self.repeat_queue(topic_id)
        if queue:
            for ref in queue:
                if ref in by_ref:
                    return by_ref[ref]
        attempted = self.attempted_refs(topic_id)
        return next((e for e in exercises if e.ref not in attempted), None)
