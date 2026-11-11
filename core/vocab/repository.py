import json
from datetime import date, datetime, timedelta

from core.common import clock
from core.common.i18n import DEFAULT_LANGUAGE, pick
from core.common.storage.db import Database
from core.vocab.models import STATUS_LEARNING, STATUS_NEW, STATUS_REVIEW, Session, Word, WordPack, WordSentence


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
        learned_at=_parse_datetime(row["learned_at"]),
        usage_note=row["usage_note"],
    )


def _row_to_sentence(row) -> WordSentence:
    return WordSentence(
        id=row["id"],
        word_id=row["word_id"],
        order_index=row["order_index"],
        sentence=row["sentence"],
        answer=row["answer"],
        translation=row["translation"],
        source=row["source"],
        times_shown=row["times_shown"] or 0,
        last_shown_at=_parse_datetime(row["last_shown_at"]),
    )


def _row_to_pack(row) -> WordPack:
    return WordPack(
        id=row["id"],
        user_id=row["user_id"],
        word_ids=json.loads(row["word_ids"]),
        status=row["status"],
        created_at=_parse_datetime(row["created_at"]),
        completed_at=_parse_datetime(row["completed_at"]),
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
    def __init__(self, db: Database, lang: str = "uk"):
        self.db = db
        # Language translations are returned in (SPEC.md 5.1). One user per
        # bot process, so it lives here; BotContext keeps it in sync.
        self.lang = lang

    # --- words: lookup ----------------------------------------------------

    def word_exists(self, user_id: int, english: str) -> bool:
        return self.find_word(user_id, english) is not None

    def find_word(self, user_id: int, english: str) -> Word | None:
        """The user's word with this English text (case-insensitive, extra
        whitespace ignored), if any."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM words WHERE user_id = ? AND english = ? COLLATE NOCASE",
                (user_id, " ".join(english.split())),
            ).fetchone()
            return self._localize_one(_row_to_word(row) if row else None)

    def get_word(self, word_id: int) -> Word | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM words WHERE id = ?", (word_id,)).fetchone()
            return self._localize_one(_row_to_word(row) if row else None)

    def get_words_by_ids(self, word_ids: list[int]) -> list[Word]:
        if not word_ids:
            return []
        with self.db.connect() as conn:
            placeholders = ",".join("?" for _ in word_ids)
            rows = conn.execute(
                f"SELECT * FROM words WHERE id IN ({placeholders})", word_ids
            ).fetchall()
        by_id = {w.id: w for w in self._localize([_row_to_word(row) for row in rows])}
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
            return self._localize_one(_row_to_word(row))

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

    # --- translations into other languages (SPEC.md 5.1) --------------------
    #
    # Ukrainian lives in words.translation / words.usage_note /
    # word_sentences.translation; other languages in word_translations /
    # sentence_translations. Every Word / WordSentence handed out is already in
    # `self.lang`; a missing translation falls back to Ukrainian (logged).

    def _localize(self, words: list[Word]) -> list[Word]:
        if self.lang == DEFAULT_LANGUAGE or not words:
            return words
        ids = [w.id for w in words]
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT word_id, translation, usage_note FROM word_translations "
                f"WHERE lang = ? AND word_id IN ({','.join('?' * len(ids))})",
                (self.lang, *ids),
            ).fetchall()
        found = {r["word_id"]: r for r in rows}
        for w in words:
            row = found.get(w.id)
            w.translation = pick(
                {DEFAULT_LANGUAGE: w.translation, self.lang: row["translation"] if row else None},
                self.lang, "word", w.english,
            )
            if w.usage_note:
                w.usage_note = pick(
                    {DEFAULT_LANGUAGE: w.usage_note, self.lang: row["usage_note"] if row else None},
                    self.lang, "usage note", w.english,
                )
        return words

    def _localize_one(self, word: Word | None) -> Word | None:
        return self._localize([word])[0] if word is not None else None

    def _localize_sentences(self, sentences: list[WordSentence]) -> list[WordSentence]:
        if self.lang == DEFAULT_LANGUAGE or not sentences:
            return sentences
        ids = [s.id for s in sentences]
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT sentence_id, translation FROM sentence_translations "
                f"WHERE lang = ? AND sentence_id IN ({','.join('?' * len(ids))})",
                (self.lang, *ids),
            ).fetchall()
        found = {r["sentence_id"]: r["translation"] for r in rows}
        for s in sentences:
            s.translation = pick(
                {DEFAULT_LANGUAGE: s.translation, self.lang: found.get(s.id)}, self.lang, "sentence", s.sentence
            )
        return sentences

    def set_word_translation(self, word_id: int, lang: str, translation: str | None = None,
                             usage_note: str | None = None) -> None:
        """Ukrainian goes to the words row itself; other languages here."""
        with self.db.connect() as conn:
            if lang == DEFAULT_LANGUAGE:
                if translation:
                    conn.execute("UPDATE words SET translation = ? WHERE id = ?", (translation, word_id))
                if usage_note:
                    conn.execute("UPDATE words SET usage_note = ? WHERE id = ?", (usage_note, word_id))
            else:
                conn.execute(
                    "INSERT INTO word_translations (word_id, lang, translation, usage_note) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(word_id, lang) DO UPDATE SET "
                    "translation = COALESCE(excluded.translation, translation), "
                    "usage_note = COALESCE(excluded.usage_note, usage_note)",
                    (word_id, lang, translation, usage_note),
                )
            conn.commit()

    def set_sentence_translation(self, sentence_id: int, lang: str, translation: str) -> None:
        with self.db.connect() as conn:
            if lang == DEFAULT_LANGUAGE:
                conn.execute("UPDATE word_sentences SET translation = ? WHERE id = ?", (translation, sentence_id))
            else:
                conn.execute(
                    "INSERT INTO sentence_translations (sentence_id, lang, translation) VALUES (?, ?, ?) "
                    "ON CONFLICT(sentence_id, lang) DO UPDATE SET translation = excluded.translation",
                    (sentence_id, lang, translation),
                )
            conn.commit()

    def sync_word_translations(self, user_id: int, lang: str, field: str, values: dict[str, str]) -> int:
        """Bulk load from content files: `values` maps lowercased english ->
        text for `field` ("translation" or "usage_note") in `lang` (not
        Ukrainian). Writes only what changed; returns how many rows."""
        assert lang != DEFAULT_LANGUAGE and field in ("translation", "usage_note")
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT w.id, w.english, wt.{field} AS v FROM words w "
                f"LEFT JOIN word_translations wt ON wt.word_id = w.id AND wt.lang = ? WHERE w.user_id = ?",
                (lang, user_id),
            ).fetchall()
            changes = []
            for row in rows:
                key = " ".join(row["english"].lower().split())
                if values.get(key) and values[key] != row["v"]:
                    changes.append((row["id"], lang, values[key]))
            if changes:
                conn.executemany(
                    f"INSERT INTO word_translations (word_id, lang, {field}) VALUES (?, ?, ?) "
                    f"ON CONFLICT(word_id, lang) DO UPDATE SET {field} = excluded.{field}",
                    changes,
                )
                conn.commit()
        return len(changes)

    def sync_sentence_translations(self, user_id: int, lang: str, values: dict[str, str]) -> int:
        """`values` maps an English sentence (with ___) -> its translation in
        `lang`; applied to every stored sentence with that text."""
        assert lang != DEFAULT_LANGUAGE
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT s.id, s.sentence, st.translation AS v FROM word_sentences s "
                "JOIN words w ON w.id = s.word_id "
                "LEFT JOIN sentence_translations st ON st.sentence_id = s.id AND st.lang = ? WHERE w.user_id = ?",
                (lang, user_id),
            ).fetchall()
            changes = [(r["id"], lang, values[r["sentence"]]) for r in rows
                       if values.get(r["sentence"]) and values[r["sentence"]] != r["v"]]
            if changes:
                conn.executemany(
                    "INSERT INTO sentence_translations (sentence_id, lang, translation) VALUES (?, ?, ?) "
                    "ON CONFLICT(sentence_id, lang) DO UPDATE SET translation = excluded.translation",
                    changes,
                )
                conn.commit()
        return len(changes)

    # --- words: daily pack selection ------------------------------------------

    def get_unlearned_words(self, user_id: int, limit: int) -> list[Word]:
        """Most useful words first (v1.1). The base used to be read in id
        order - and it is mostly an alphabetical list, so packs were full of
        rare "a..." words (abate, abduct) long before common ones.

        Order: words without a known frequency first (in practice: added by
        hand via "Додати слово", so wanted soon), in the order added; then by
        frequency band (half a Zipf point, high first), and inside a band in a
        fixed pseudo-random order - not alphabetical, but the same on every
        call, so the choice is stable and testable."""
        if limit <= 0:
            return []
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM words WHERE user_id = ? AND learned_at IS NULL "
                "ORDER BY frequency IS NOT NULL, ROUND(frequency * 2) DESC, "
                "CASE WHEN frequency IS NULL THEN id ELSE (id * 7919) % 10007 END "
                "LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return self._localize([_row_to_word(r) for r in rows])

    def set_usage_note(self, word_id: int, note: str | None) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE words SET usage_note = ? WHERE id = ?", (note, word_id))
            conn.commit()

    def set_usage_notes(self, user_id: int, notes: dict[str, str]) -> int:
        """`notes`: lowercased english -> note. Returns how many words changed."""
        return self._sync_column(user_id, "usage_note", notes)

    def set_frequencies(self, user_id: int, frequencies: dict[str, float]) -> int:
        """`frequencies`: lowercased english -> Zipf value. Returns how many
        of the user's words changed."""
        return self._sync_column(user_id, "frequency", frequencies)

    def _sync_column(self, user_id: int, column: str, values: dict) -> int:
        """Sets `column` from `values` (keyed by lowercased, space-normalised
        english), touching only rows whose value actually differs - so the
        startup sync is one table read when nothing changed."""
        with self.db.connect() as conn:
            rows = conn.execute(f"SELECT id, english, {column} AS v FROM words WHERE user_id = ?", (user_id,)).fetchall()
            updates = []
            for row in rows:
                key = " ".join(row["english"].lower().split())
                if key in values and values[key] != row["v"]:
                    updates.append((values[key], row["id"]))
            if updates:
                conn.executemany(f"UPDATE words SET {column} = ? WHERE id = ?", updates)
                conn.commit()
        return len(updates)

    def get_random_learned_words(self, user_id: int, limit: int) -> list[Word]:
        if limit <= 0:
            return []
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM words WHERE user_id = ? AND learned_at IS NOT NULL "
                "ORDER BY RANDOM() LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return self._localize([_row_to_word(r) for r in rows])

    def set_learned(self, word_id: int, learned: bool, when: datetime | None = None) -> None:
        learned_at = (when or clock.now()).isoformat() if learned else None
        with self.db.connect() as conn:
            conn.execute("UPDATE words SET learned_at = ? WHERE id = ?", (learned_at, word_id))
            conn.commit()

    def count_learned(self, user_id: int) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM words WHERE user_id = ? AND learned_at IS NOT NULL",
                (user_id,),
            ).fetchone()
            return row["c"]

    # --- words: exercises helpers --------------------------------------

    def get_words_by_translation(self, user_id: int, translation: str) -> list[Word]:
        """All of the user's words sharing this exact translation (case-
        insensitive) - used by the "translate uk -> en" study mode so a
        synonym counts as correct too (SPEC.md 6.2 #3)."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT w.* FROM words w LEFT JOIN word_translations wt ON wt.word_id = w.id AND wt.lang = ? "
                "WHERE w.user_id = ? AND COALESCE(wt.translation, w.translation) = ? COLLATE NOCASE",
                (self.lang, user_id, translation.strip()),
            ).fetchall()
            return self._localize([_row_to_word(r) for r in rows])

    def get_random_translations(self, user_id: int, exclude_word_id: int, exclude_translation: str, limit: int = 3) -> list[str]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT COALESCE(wt.translation, w.translation) AS translation FROM words w "
                "LEFT JOIN word_translations wt ON wt.word_id = w.id AND wt.lang = ? "
                "WHERE w.user_id = ? AND w.id != ? AND COALESCE(wt.translation, w.translation) != ? COLLATE NOCASE "
                "ORDER BY RANDOM() LIMIT ?",
                (self.lang, user_id, exclude_word_id, exclude_translation, limit),
            ).fetchall()
            return [r["translation"] for r in rows]

    def get_random_word(self, user_id: int) -> Word | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM words WHERE user_id = ? ORDER BY RANDOM() LIMIT 1",
                (user_id,),
            ).fetchone()
            return self._localize_one(_row_to_word(row) if row else None)

    def get_random_words(self, user_id: int, limit: int) -> list[Word]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM words WHERE user_id = ? ORDER BY RANDOM() LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return self._localize([_row_to_word(r) for r in rows])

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
        """Superseded by core/motivation (v1.1) - /stats no longer uses it:
        it only counted sessions of the old "full cycle", which is no longer
        offered, so it stayed 0. Consecutive completed daily sessions, ending today or yesterday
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

    # --- word packs (SPEC.md 6.1) ------------------------------------------
    #
    # No per-word progress is tracked against a pack: every study mode always
    # works the full pack (SPEC.md 6.1/6.2 - "кожен режим має свій локальний
    # прогрес, ізольований від глобального статусу"). The only thing that
    # moves a pack's words into `learned_at` is mark_words_learned below,
    # called once for the whole pack by "✅ Пакет вивчено" - never per-word
    # from inside a mode.

    def get_active_pack(self, user_id: int) -> WordPack | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM word_packs WHERE user_id = ? AND status = 'active' "
                "ORDER BY id DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            return _row_to_pack(row) if row else None

    def get_pack(self, pack_id: int) -> WordPack | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM word_packs WHERE id = ?", (pack_id,)).fetchone()
            return _row_to_pack(row) if row else None

    def create_pack(self, user_id: int, word_ids: list[int]) -> WordPack:
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO word_packs (user_id, word_ids, status) VALUES (?, ?, 'active')",
                (user_id, json.dumps(word_ids)),
            )
            pack_id = cur.lastrowid
            conn.commit()
            row = conn.execute("SELECT * FROM word_packs WHERE id = ?", (pack_id,)).fetchone()
            return _row_to_pack(row)

    def complete_pack(self, pack_id: int, completed_at: datetime) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE word_packs SET status = 'completed', completed_at = ? WHERE id = ?",
                (completed_at.isoformat(), pack_id),
            )
            conn.commit()

    def mark_words_learned(self, word_ids: list[int], when: datetime | None = None) -> None:
        """"✅ Пакет вивчено": the whole pack's words become `learned_at` in
        one shot. Words already learned (the pack's "вивчені" half) are just
        re-stamped - harmless, keeps this a single uniform statement."""
        if not word_ids:
            return
        with self.db.connect() as conn:
            timestamp = (when or clock.now()).isoformat()
            placeholders = ",".join("?" for _ in word_ids)
            conn.execute(
                f"UPDATE words SET learned_at = ? WHERE id IN ({placeholders})",
                [timestamp, *word_ids],
            )
            conn.commit()

    # --- fill-the-blank sentences -----------------------------------------

    def get_sentences(self, word_id: int) -> list[WordSentence]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM word_sentences WHERE word_id = ? ORDER BY order_index", (word_id,)
            ).fetchall()
            return self._localize_sentences([_row_to_sentence(r) for r in rows])

    def mark_sentence_shown(self, sentence_id: int, when: datetime | None = None) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE word_sentences SET times_shown = times_shown + 1, last_shown_at = ? WHERE id = ?",
                ((when or clock.now()).isoformat(), sentence_id),
            )
            conn.commit()

    def get_sentence(self, sentence_id: int) -> WordSentence | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM word_sentences WHERE id = ?", (sentence_id,)).fetchone()
            return self._localize_sentences([_row_to_sentence(row)])[0] if row else None

    def add_sentence(self, word_id: int, sentence: str, answer: str, translation: str, source: str) -> WordSentence:
        """Appended after the word's existing sentences."""
        with self.db.connect() as conn:
            next_index = conn.execute(
                "SELECT COALESCE(MAX(order_index), 0) + 1 AS n FROM word_sentences WHERE word_id = ?",
                (word_id,),
            ).fetchone()["n"]
            cur = conn.execute(
                "INSERT INTO word_sentences (word_id, order_index, sentence, answer, translation, source) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (word_id, next_index, sentence, answer, translation, source),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM word_sentences WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self._localize_sentences([_row_to_sentence(row)])[0]

    def add_prepared_sentences(self, word_id: int, items: list[tuple[str, str, str]]) -> None:
        """Puts (sentence, answer, translation) items first in the word's
        order, ahead of any AI sentences it already got before the prepared
        ones existed."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE word_sentences SET order_index = order_index + ? WHERE word_id = ?",
                (len(items), word_id),
            )
            conn.executemany(
                "INSERT INTO word_sentences (word_id, order_index, sentence, answer, translation, source) "
                "VALUES (?, ?, ?, ?, ?, 'prepared')",
                [(word_id, i, sentence, answer, translation) for i, (sentence, answer, translation) in enumerate(items, start=1)],
            )
            conn.commit()

    def delete_sentences_by_source(self, source: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "DELETE FROM sentence_translations WHERE sentence_id IN "
                "(SELECT id FROM word_sentences WHERE source = ?)",
                (source,),
            )
            conn.execute("DELETE FROM word_sentences WHERE source = ?", (source,))
            conn.commit()

    def word_ids_with_sentences(self, source: str) -> set[int]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT word_id FROM word_sentences WHERE source = ?", (source,)
            ).fetchall()
            return {r["word_id"] for r in rows}

    def get_words_by_english(self, user_id: int) -> dict[str, Word]:
        """All the user's words keyed by lowercased English text."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM words WHERE user_id = ?", (user_id,)).fetchall()
            return {r["english"].strip().lower(): _row_to_word(r) for r in rows}  # sync only: Ukrainian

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
