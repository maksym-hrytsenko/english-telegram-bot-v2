import json
import uuid
from datetime import datetime

from core.common.i18n import DEFAULT_LANGUAGE, log_missing
from core.common.storage.db import Database
from core.common.storage.scoped import UserScopedRepository
from core.practice.models import PracticeStats, PracticeTask

# A task leaves "Робота над помилками" after this many correct answers in a row.
MISTAKE_CLEAR_STREAK = 2


# Payload fields written in Ukrainian; other languages override exactly these
# (core/practice/translations.py).
TRANSLATABLE_FIELDS = ("uk", "explanation", "situation", "q")
_CYRILLIC = set("абвгґдеєжзиіїйклмнопрстуфхцчшщьюя")


def _has_ukrainian(value) -> bool:
    return isinstance(value, str) and bool(_CYRILLIC & set(value.lower()))


def localize_payload(payload: dict, translations: dict | None, lang: str, key: str) -> dict:
    """The payload with its Ukrainian fields replaced by `lang` ones; a
    field without a translation stays Ukrainian (logged)."""
    if lang == DEFAULT_LANGUAGE:
        return payload
    other = (translations or {}).get(lang) or {}
    result = dict(payload)
    for field in TRANSLATABLE_FIELDS:
        if not _has_ukrainian(payload.get(field)):
            continue
        if other.get(field):
            result[field] = other[field]
        else:
            log_missing(lang, "practice task", f"{key}.{field}")
    return result


def _row_to_task(row, lang: str = DEFAULT_LANGUAGE) -> PracticeTask:
    translations = json.loads(row["translations"]) if row["translations"] else None
    return PracticeTask(
        id=row["id"],
        mode=row["mode"],
        key=row["key"],
        payload=localize_payload(json.loads(row["payload"]), translations, lang, f"{row['mode']}:{row['key']}"),
        source=row["source"],
    )


def _placeholders(values) -> str:
    return ",".join("?" * len(values))


class PracticeRepository(UserScopedRepository):
    """Tasks are shared and handed out in `self.lang` (SPEC.md 5.1);
    progress and stats are per user (explicit `user_id`)."""

    # --- tasks ---------------------------------------------------------

    def sync_prepared(self, mode: str, items: list[tuple[str, dict]]) -> None:
        """Adds the file's tasks by id; an edited task gets its new payload
        (its progress stays - it is keyed by the row id)."""
        with self.db.connect() as conn:
            conn.executemany(
                "INSERT INTO practice_tasks (mode, key, payload, source) VALUES (?, ?, ?, 'prepared') "
                "ON CONFLICT(mode, key) DO UPDATE SET payload = excluded.payload WHERE source = 'prepared'",
                [(mode, key, json.dumps(payload, ensure_ascii=False)) for key, payload in items],
            )
            conn.commit()

    def add_generated(self, mode: str, payloads: list[dict], source: str,
                      translations: list[dict] | None = None) -> list[PracticeTask]:
        """`translations[i]` - {lang: {field: text}} for payloads[i] (the AI
        writes every language at once)."""
        added = []
        with self.db.connect() as conn:
            for i, payload in enumerate(payloads):
                key = f"{source}-{uuid.uuid4().hex[:12]}"
                tr = translations[i] if translations and i < len(translations) else None
                cursor = conn.execute(
                    "INSERT INTO practice_tasks (mode, key, payload, source, translations) VALUES (?, ?, ?, ?, ?)",
                    (mode, key, json.dumps(payload, ensure_ascii=False), source,
                     json.dumps(tr, ensure_ascii=False) if tr else None),
                )
                shown = localize_payload(payload, tr, self.lang, f"{mode}:{key}")
                added.append(PracticeTask(id=cursor.lastrowid, mode=mode, key=key, payload=shown, source=source))
            conn.commit()
        return added

    def sync_translations(self, mode: str, lang: str, values: dict[str, dict]) -> int:
        """`values`: task id in the content file -> {field: text in `lang`}.
        Writes only what changed; returns rows changed."""
        changed = 0
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, key, translations FROM practice_tasks WHERE mode = ? AND source = 'prepared'", (mode,)
            ).fetchall()
            for r in rows:
                new = {k: v for k, v in (values.get(r["key"]) or {}).items() if k in TRANSLATABLE_FIELDS and v}
                if not new:
                    continue
                current = json.loads(r["translations"]) if r["translations"] else {}
                if current.get(lang) == new:
                    continue
                current[lang] = new
                conn.execute(
                    "UPDATE practice_tasks SET translations = ? WHERE id = ?",
                    (json.dumps(current, ensure_ascii=False), r["id"]),
                )
                changed += 1
            conn.commit()
        return changed

    def delete_by_source(self, source: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "DELETE FROM practice_progress WHERE task_id IN (SELECT id FROM practice_tasks WHERE source = ?)",
                (source,),
            )
            conn.execute("DELETE FROM practice_tasks WHERE source = ?", (source,))
            conn.commit()

    def get_task(self, task_id: int) -> PracticeTask | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM practice_tasks WHERE id = ?", (task_id,)).fetchone()
        return _row_to_task(row, self.lang) if row else None

    def unseen_tasks(self, user_id: int, mode: str, limit: int, exclude_ids=()) -> list[PracticeTask]:
        """Tasks the user has never answered: the file's first, in random order."""
        exclude = list(exclude_ids) or [0]
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT t.* FROM practice_tasks t LEFT JOIN practice_progress p "
                "ON p.task_id = t.id AND p.user_id = ? "
                f"WHERE t.mode = ? AND p.task_id IS NULL AND t.id NOT IN ({_placeholders(exclude)}) "
                "ORDER BY t.source != 'prepared', RANDOM() LIMIT ?",
                (user_id, mode, *exclude, limit),
            ).fetchall()
        return [_row_to_task(r, self.lang) for r in rows]

    def least_recent_tasks(self, user_id: int, mode: str, limit: int, exclude_ids=()) -> list[PracticeTask]:
        """Fallback when nothing new is left and the AI could not make more:
        the tasks shown longest ago."""
        exclude = list(exclude_ids) or [0]
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT t.* FROM practice_tasks t LEFT JOIN practice_progress p "
                "ON p.task_id = t.id AND p.user_id = ? "
                f"WHERE t.mode = ? AND t.id NOT IN ({_placeholders(exclude)}) "
                "ORDER BY p.last_answered_at IS NOT NULL, p.last_answered_at, RANDOM() LIMIT ?",
                (user_id, mode, *exclude, limit),
            ).fetchall()
        return [_row_to_task(r, self.lang) for r in rows]

    def sample_payloads(self, mode: str, limit: int, source: str | None = None) -> list[dict]:
        query = "SELECT payload FROM practice_tasks WHERE mode = ?"
        params: list = [mode]
        if source:
            query += " AND source = ?"
            params.append(source)
        with self.db.connect() as conn:
            rows = conn.execute(query + " ORDER BY RANDOM() LIMIT ?", (*params, limit)).fetchall()
        return [json.loads(r["payload"]) for r in rows]

    # --- progress / "Робота над помилками" --------------------------------

    def record_answer(self, user_id: int, task_id: int, correct: bool, when: datetime) -> bool:
        """Stores the answer. A wrong one puts the task into the mistakes
        list; correct ones in a row take it out after MISTAKE_CLEAR_STREAK.
        Returns whether the task was in the list BEFORE this answer (so an
        "✏️ Це автокорекція" can restore it, see `accept_after_all`)."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM practice_progress WHERE user_id = ? AND task_id = ?", (user_id, task_id)
            ).fetchone()
            was_in_mistakes = bool(row and row["in_mistakes"])
            streak = row["mistake_streak"] if row else 0
            if correct:
                streak = streak + 1 if was_in_mistakes else 0
                in_mistakes = was_in_mistakes and streak < MISTAKE_CLEAR_STREAK
            else:
                streak = 0
                in_mistakes = True
            conn.execute(
                "INSERT INTO practice_progress (user_id, task_id, correct_count, wrong_count, in_mistakes, "
                "mistake_streak, last_answered_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id, task_id) DO UPDATE SET correct_count = correct_count + excluded.correct_count, "
                "wrong_count = wrong_count + excluded.wrong_count, in_mistakes = excluded.in_mistakes, "
                "mistake_streak = excluded.mistake_streak, last_answered_at = excluded.last_answered_at",
                (user_id, task_id, int(correct), int(not correct), int(in_mistakes), streak, when.isoformat()),
            )
            conn.commit()
        return was_in_mistakes

    def accept_after_all(self, user_id: int, task_id: int, was_in_mistakes: bool) -> None:
        """"✏️ Це автокорекція — зарахувати": turns the last wrong answer
        into a correct one, as if `record_answer(correct=True)` had run."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM practice_progress WHERE user_id = ? AND task_id = ?", (user_id, task_id)
            ).fetchone()
            if row is None:
                return
            conn.execute(
                "UPDATE practice_progress SET correct_count = correct_count + 1, "
                "wrong_count = MAX(0, wrong_count - 1), in_mistakes = ?, mistake_streak = ? "
                "WHERE user_id = ? AND task_id = ?",
                (int(was_in_mistakes), int(was_in_mistakes), user_id, task_id),
            )
            conn.commit()

    def mistake_tasks(self, user_id: int, limit: int, exclude_ids=()) -> list[PracticeTask]:
        """Tasks in the mistakes list, the ones answered longest ago first."""
        exclude = list(exclude_ids) or [0]
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT t.* FROM practice_tasks t JOIN practice_progress p ON p.task_id = t.id "
                f"WHERE p.user_id = ? AND p.in_mistakes = 1 AND t.id NOT IN ({_placeholders(exclude)}) "
                "ORDER BY p.last_answered_at LIMIT ?",
                (user_id, *exclude, limit),
            ).fetchall()
        return [_row_to_task(r, self.lang) for r in rows]

    def count_mistakes(self, user_id: int) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM practice_progress WHERE user_id = ? AND in_mistakes = 1", (user_id,)
            ).fetchone()
        return row["n"]

    # --- stats ---------------------------------------------------------

    def _ensure_stats(self, conn, user_id: int) -> None:
        conn.execute("INSERT OR IGNORE INTO practice_stats (user_id) VALUES (?)", (user_id,))

    def get_stats(self, user_id: int) -> PracticeStats:
        with self.db.connect() as conn:
            self._ensure_stats(conn, user_id)
            conn.commit()
            row = conn.execute("SELECT * FROM practice_stats WHERE user_id = ?", (user_id,)).fetchone()
        return PracticeStats(
            rounds_played=row["rounds_played"], blitz_best=row["blitz_best"], mistakes=self.count_mistakes(user_id)
        )

    def record_round(self, user_id: int, when: datetime) -> None:
        with self.db.connect() as conn:
            self._ensure_stats(conn, user_id)
            conn.execute(
                "UPDATE practice_stats SET rounds_played = rounds_played + 1, last_played_at = ? WHERE user_id = ?",
                (when.isoformat(), user_id),
            )
            conn.commit()

    def record_blitz(self, user_id: int, score: int, when: datetime) -> tuple[int, bool]:
        """Counts the round; returns (best score so far, whether this is a new record)."""
        with self.db.connect() as conn:
            self._ensure_stats(conn, user_id)
            previous = conn.execute("SELECT blitz_best FROM practice_stats WHERE user_id = ?", (user_id,)).fetchone()[0]
            conn.execute(
                "UPDATE practice_stats SET rounds_played = rounds_played + 1, blitz_best = MAX(blitz_best, ?), "
                "last_played_at = ? WHERE user_id = ?",
                (score, when.isoformat(), user_id),
            )
            conn.commit()
        return max(previous, score), score > previous
