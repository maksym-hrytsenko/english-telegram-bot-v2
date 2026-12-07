import json
from datetime import date, datetime, timedelta

from core.common import clock
from core.common.i18n import DEFAULT_LANGUAGE, pick
from core.common.storage.db import Database
from core.common.storage.scoped import UserScopedRepository
from core.vocab.models import STATUS_LEARNING, STATUS_NEW, STATUS_REVIEW, Session, Word, WordPack, WordSentence


def _parse_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _parse_datetime(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


# Words are shared by all users (SPEC.md 4.3); a user's SRS state of a word is
# in user_words (no row: still new). Every query below reads a word through
# this join, as seen by one user (the first "?" parameter).
_WORD_SELECT = (
    "SELECT w.id, w.english, w.translation, w.example, w.usage_note, "
    "COALESCE(uw.status, 'new') AS status, COALESCE(uw.interval, 0) AS interval, "
    "COALESCE(uw.ease_factor, 2.5) AS ease_factor, COALESCE(uw.repetitions, 0) AS repetitions, "
    "uw.due_date, uw.last_reviewed_at, uw.learned_at, COALESCE(uw.added_at, w.created_at) AS created_at "
    "FROM words w LEFT JOIN user_words uw ON uw.word_id = w.id AND uw.user_id = ? "
)
# The words a user learns: the shared base plus the words they added by hand.
_IN_POOL = "(w.is_base = 1 OR uw.user_id IS NOT NULL)"

_SENTENCE_SELECT = (
    "SELECT s.id, s.word_id, s.order_index, s.sentence, s.answer, s.translation, s.source, "
    "COALESCE(v.times_shown, 0) AS times_shown, v.last_shown_at "
    "FROM word_sentences s LEFT JOIN user_sentence_views v ON v.sentence_id = s.id AND v.user_id = ? "
)


def _norm(english: str) -> str:
    return " ".join(english.split())


def _row_to_word(row, user_id: int) -> Word:
    return Word(
        id=row["id"],
        user_id=user_id,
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


class VocabRepository(UserScopedRepository):
    """Words, sentences and packs. Content (words, sentences, translations)
    is shared; progress is per user: methods take `user_id` explicitly, or -
    the ones addressed by a word / sentence id - default to the current user
    (UserScopedRepository.user_id). Words are returned in `self.lang`."""

    def _uid(self, user_id: int | None) -> int:
        return user_id if user_id is not None else self.user_id

    def _words(self, conn, user_id: int, where: str, params: tuple = (), tail: str = "") -> list[Word]:
        rows = conn.execute(f"{_WORD_SELECT} WHERE {where} {tail}", (user_id, *params)).fetchall()
        return [_row_to_word(r, user_id) for r in rows]

    @staticmethod
    def _touch_user_word(conn, user_id: int, word_id: int, **fields) -> None:
        conn.execute("INSERT OR IGNORE INTO user_words (user_id, word_id) VALUES (?, ?)", (user_id, word_id))
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE user_words SET {sets} WHERE user_id = ? AND word_id = ?",
                         (*fields.values(), user_id, word_id))

    @classmethod
    def _stamp_learned(cls, conn, user_id: int, word_id: int, timestamp: str) -> None:
        cls._touch_user_word(conn, user_id, word_id)
        conn.execute(
            "UPDATE user_words SET first_learned_at = CASE WHEN learned_at IS NULL "
            "THEN COALESCE(first_learned_at, ?) ELSE first_learned_at END, learned_at = ? "
            "WHERE user_id = ? AND word_id = ?", (timestamp, timestamp, user_id, word_id))

    # --- words: lookup ----------------------------------------------------

    def word_exists(self, user_id: int, english: str) -> bool:
        return self.find_word(user_id, english) is not None

    def find_word(self, user_id: int, english: str) -> Word | None:
        """The word with this English text (case-insensitive, extra whitespace
        ignored) among the words the user learns, if any."""
        with self.db.connect() as conn:
            words = self._words(conn, user_id, f"w.english = ? COLLATE NOCASE AND {_IN_POOL}", (_norm(english),), "LIMIT 1")
        return self._localize_one(words[0] if words else None)

    def find_in_dictionary(self, english: str, user_id: int | None = None) -> Word | None:
        """The word anywhere in the shared dictionary - also one another user
        added by hand - as seen by `user_id`."""
        with self.db.connect() as conn:
            words = self._words(conn, self._uid(user_id), "w.english = ? COLLATE NOCASE", (_norm(english),),
                                "ORDER BY w.id LIMIT 1")
        return self._localize_one(words[0] if words else None)

    def get_word(self, word_id: int, user_id: int | None = None) -> Word | None:
        with self.db.connect() as conn:
            words = self._words(conn, self._uid(user_id), "w.id = ?", (word_id,))
        return self._localize_one(words[0] if words else None)

    def get_words_by_ids(self, word_ids: list[int], user_id: int | None = None) -> list[Word]:
        if not word_ids:
            return []
        with self.db.connect() as conn:
            words = self._words(conn, self._uid(user_id), f"w.id IN ({','.join('?' * len(word_ids))})", tuple(word_ids))
        by_id = {w.id: w for w in self._localize(words)}
        return [by_id[wid] for wid in word_ids if wid in by_id]

    def count_words(self, user_id: int) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS c FROM words w LEFT JOIN user_words uw ON uw.word_id = w.id AND uw.user_id = ? "
                f"WHERE {_IN_POOL}",
                (user_id,),
            ).fetchone()
            return row["c"]

    # --- words: creation / mutation ----------------------------------------

    def add_word(self, user_id: int, english: str, translation: str, example: str | None = None) -> Word:
        """A word the user added by hand. Already in the shared dictionary:
        that word is put into the user's learning (no duplicate row, the
        stored translations stay); otherwise it is added to the dictionary
        (outside the shared base - only who adds it gets it in packs)."""
        existing = self.find_in_dictionary(english, user_id)
        with self.db.connect() as conn:
            if existing is not None:
                word_id = existing.id
            else:
                word_id = conn.execute(
                    "INSERT INTO words (user_id, english, translation, example, status, is_base) "
                    "VALUES (?, ?, ?, ?, 'new', 0)",
                    (user_id, _norm(english), translation.strip(), example),
                ).lastrowid
            self._touch_user_word(conn, user_id, word_id)
            self._mark_requested(conn, user_id, word_id)
            conn.commit()
        return self.get_word(word_id, user_id)

    @staticmethod
    def _mark_requested(conn, user_id: int, word_id: int) -> None:
        # milliseconds: several words sent within a second keep their order
        conn.execute("UPDATE user_words SET requested_at = strftime('%Y-%m-%d %H:%M:%f', 'now') "
                     "WHERE user_id = ? AND word_id = ?", (user_id, word_id))

    def mark_requested(self, user_id: int, word_id: int) -> None:
        """The user asked for a word they already have (met it again in a book):
        it moves to the front of the next packs."""
        with self.db.connect() as conn:
            self._touch_user_word(conn, user_id, word_id)
            self._mark_requested(conn, user_id, word_id)
            conn.commit()

    def add_base_word(self, english: str, translation: str, example: str | None = None) -> Word:
        """A word of the shared base every user learns (imports, tests)."""
        with self.db.connect() as conn:
            word_id = conn.execute(
                "INSERT INTO words (user_id, english, translation, example, status, is_base) VALUES (?, ?, ?, ?, 'new', 1)",
                (self.user_id, _norm(english), translation.strip(), example),
            ).lastrowid
            conn.commit()
        return self.get_word(word_id)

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
        user_id: int | None = None,
    ) -> None:
        with self.db.connect() as conn:
            self._touch_user_word(
                conn, self._uid(user_id), word_id,
                interval=interval, ease_factor=ease_factor, repetitions=repetitions,
                due_date=due_date.isoformat(), status=status, last_reviewed_at=last_reviewed_at.isoformat(),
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

    def sync_word_translations(self, lang: str, field: str, values: dict[str, str]) -> int:
        """Bulk load from content files: `values` maps lowercased english ->
        text for `field` ("translation" or "usage_note") in `lang` (not
        Ukrainian). Writes only what changed; returns how many rows."""
        assert lang != DEFAULT_LANGUAGE and field in ("translation", "usage_note")
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT w.id, w.english, wt.{field} AS v FROM words w "
                f"LEFT JOIN word_translations wt ON wt.word_id = w.id AND wt.lang = ?",
                (lang,),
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

    def sync_sentence_translations(self, lang: str, values: dict[str, str]) -> int:
        """`values` maps an English sentence (with ___) -> its translation in
        `lang`; applied to every stored sentence with that text."""
        assert lang != DEFAULT_LANGUAGE
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT s.id, s.sentence, st.translation AS v FROM word_sentences s "
                "LEFT JOIN sentence_translations st ON st.sentence_id = s.id AND st.lang = ?",
                (lang,),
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

        Order: the words the user asked for first - added by hand or sent
        from Lexi Reader, also ones already in the shared base - those of a
        later day first (wanted soon), inside a day in the usual order; then
        other hand-added words; then words without a known frequency; then by frequency
        band (half a Zipf point, high first), and inside a band in a fixed
        pseudo-random order - not alphabetical, but the same on every call,
        so the choice is stable and testable."""
        if limit <= 0:
            return []
        with self.db.connect() as conn:
            level_filter, level_params = self._level_filter(conn, user_id)
            words = self._words(
                conn, user_id, f"{_IN_POOL} AND uw.learned_at IS NULL{level_filter}", (*level_params, limit),
                "ORDER BY uw.requested_at IS NULL, date(uw.requested_at) DESC, "
                "w.is_base, w.frequency IS NOT NULL, ROUND(w.frequency * 2) DESC, "
                "CASE WHEN w.frequency IS NULL OR w.is_base = 0 THEN w.id ELSE (w.id * 7919) % 10007 END "
                "LIMIT ?",
            )
        return self._localize(words)

    @staticmethod
    def _level_filter(conn, user_id: int) -> tuple[str, tuple]:
        """SQL (and its parameters) keeping new words to the levels the user
        chose (core/vocab/levels.py). Words the user added by hand or asked for
        (`uw.requested_at`) and words without a level always pass; nothing
        chosen = no filter. Needs `user_words uw` joined for the user."""
        from core.vocab import levels as word_levels

        row = conn.execute("SELECT word_levels FROM users WHERE id = ?", (user_id,)).fetchone()
        chosen = word_levels.parse(row["word_levels"] if row else None)
        if chosen == word_levels.LEVELS:
            return "", ()
        marks = ", ".join("?" for _ in chosen)
        return f" AND (w.is_base = 0 OR uw.requested_at IS NOT NULL OR w.level IS NULL OR w.level IN ({marks}))", chosen

    def ids_in_chosen_levels(self, user_id: int, word_ids: list[int]) -> set[int]:
        """Those of `word_ids` that new packs of the user may contain (see
        _level_filter) - to refit the current pack after a change of levels."""
        if not word_ids:
            return set()
        with self.db.connect() as conn:
            level_filter, level_params = self._level_filter(conn, user_id)
            rows = conn.execute(
                f"SELECT w.id FROM words w LEFT JOIN user_words uw ON uw.word_id = w.id AND uw.user_id = ? "
                f"WHERE w.id IN ({','.join('?' * len(word_ids))}){level_filter}",
                (user_id, *word_ids, *level_params),
            ).fetchall()
        return {r["id"] for r in rows}

    def count_base_words_by_level(self, user_id: int) -> dict[str, tuple[int, int]]:
        """Level -> (base words of that level, how many of them the user has
        learned) - shown next to each level in the level picker."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT w.level, COUNT(*) AS total, COUNT(uw.learned_at) AS learned FROM words w "
                "LEFT JOIN user_words uw ON uw.word_id = w.id AND uw.user_id = ? "
                "WHERE w.is_base = 1 AND w.level IS NOT NULL GROUP BY w.level",
                (user_id,),
            ).fetchall()
        return {r["level"]: (r["total"], r["learned"]) for r in rows}

    def set_levels(self, levels: dict[str, str]) -> int:
        """`levels`: lowercased english -> CEFR level. Returns how many words
        changed."""
        return self._sync_column("level", levels)

    def set_usage_note(self, word_id: int, note: str | None) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE words SET usage_note = ? WHERE id = ?", (note, word_id))
            conn.commit()

    def set_usage_notes(self, notes: dict[str, str]) -> int:
        """`notes`: lowercased english -> note. Returns how many words changed."""
        return self._sync_column("usage_note", notes)

    def set_frequencies(self, frequencies: dict[str, float]) -> int:
        """`frequencies`: lowercased english -> Zipf value. Returns how many
        words changed."""
        return self._sync_column("frequency", frequencies)

    def _sync_column(self, column: str, values: dict) -> int:
        """Sets `column` of the shared words from `values` (keyed by
        lowercased, space-normalised english), touching only rows whose value
        actually differs - so the startup sync is one table read when nothing
        changed."""
        with self.db.connect() as conn:
            rows = conn.execute(f"SELECT id, english, {column} AS v FROM words").fetchall()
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
            words = self._words(conn, user_id, "uw.learned_at IS NOT NULL", (limit,), "ORDER BY RANDOM() LIMIT ?")
        return self._localize(words)

    def set_learned(self, word_id: int, learned: bool, when: datetime | None = None, user_id: int | None = None) -> None:
        with self.db.connect() as conn:
            if learned:
                self._stamp_learned(conn, self._uid(user_id), word_id, (when or clock.now()).isoformat())
            else:
                self._touch_user_word(conn, self._uid(user_id), word_id, learned_at=None)
            conn.commit()

    def count_learned(self, user_id: int) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM user_words WHERE user_id = ? AND learned_at IS NOT NULL", (user_id,)
            ).fetchone()
            return row["c"]

    # --- words: exercises helpers --------------------------------------

    def get_words_by_translation(self, user_id: int, translation: str) -> list[Word]:
        """All of the user's words sharing this exact translation (case-
        insensitive) - used by the "translate uk -> en" study mode so a
        synonym counts as correct too (SPEC.md 6.2 #3)."""
        with self.db.connect() as conn:
            rows = conn.execute(
                f"{_WORD_SELECT} LEFT JOIN word_translations wt ON wt.word_id = w.id AND wt.lang = ? "
                f"WHERE {_IN_POOL} AND COALESCE(wt.translation, w.translation) = ? COLLATE NOCASE",
                (user_id, self.lang, translation.strip()),
            ).fetchall()
        return self._localize([_row_to_word(r, user_id) for r in rows])

    def get_random_translations(self, user_id: int, exclude_word_id: int, exclude_translation: str, limit: int = 3) -> list[str]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT COALESCE(wt.translation, w.translation) AS translation FROM words w "
                "LEFT JOIN user_words uw ON uw.word_id = w.id AND uw.user_id = ? "
                "LEFT JOIN word_translations wt ON wt.word_id = w.id AND wt.lang = ? "
                f"WHERE {_IN_POOL} AND w.id != ? AND COALESCE(wt.translation, w.translation) != ? COLLATE NOCASE "
                "ORDER BY RANDOM() LIMIT ?",
                (user_id, self.lang, exclude_word_id, exclude_translation, limit),
            ).fetchall()
            return [r["translation"] for r in rows]

    def get_random_word(self, user_id: int) -> Word | None:
        words = self.get_random_words(user_id, 1)
        return words[0] if words else None

    def get_random_words(self, user_id: int, limit: int) -> list[Word]:
        with self.db.connect() as conn:
            words = self._words(conn, user_id, _IN_POOL, (limit,), "ORDER BY RANDOM() LIMIT ?")
        return self._localize(words)

    # --- review logs / stats --------------------------------------------

    def log_review(self, word_id: int, session_date: date, exercise_type: str, quality: int,
                   user_id: int | None = None) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO review_logs (word_id, user_id, session_date, exercise_type, quality) "
                "VALUES (?, ?, ?, ?, ?)",
                (word_id, self._uid(user_id), session_date.isoformat(), exercise_type, quality),
            )
            conn.commit()

    def counts_by_status(self, user_id: int) -> dict[str, int]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT COALESCE(uw.status, 'new') AS status, COUNT(*) AS c FROM words w "
                f"LEFT JOIN user_words uw ON uw.word_id = w.id AND uw.user_id = ? WHERE {_IN_POOL} "
                "GROUP BY COALESCE(uw.status, 'new')",
                (user_id,),
            ).fetchall()
            return {r["status"]: r["c"] for r in rows}

    def count_due(self, user_id: int, target_date: date) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM user_words WHERE user_id = ? AND status IN (?, ?) AND due_date <= ?",
                (user_id, STATUS_LEARNING, STATUS_REVIEW, target_date.isoformat()),
            ).fetchone()
            return row["c"]

    def recent_accuracy(self, user_id: int, last_n: int) -> float | None:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT quality FROM review_logs WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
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

    def set_pack_words(self, pack_id: int, word_ids: list[int]) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE word_packs SET word_ids = ? WHERE id = ?", (json.dumps(word_ids), pack_id))
            conn.commit()

    def complete_pack(self, pack_id: int, completed_at: datetime) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE word_packs SET status = 'completed', completed_at = ? WHERE id = ?",
                (completed_at.isoformat(), pack_id),
            )
            conn.commit()

    def mark_words_learned(self, word_ids: list[int], when: datetime | None = None,
                           user_id: int | None = None) -> None:
        """"✅ Пакет вивчено": the whole pack's words become `learned_at` in
        one shot. Words already learned (the pack's "вивчені" half) are just
        re-stamped - harmless, keeps this a single uniform statement."""
        if not word_ids:
            return
        uid = self._uid(user_id)
        with self.db.connect() as conn:
            timestamp = (when or clock.now()).isoformat()
            for word_id in word_ids:
                self._stamp_learned(conn, uid, word_id, timestamp)
            conn.commit()

    # --- fill-the-blank sentences -----------------------------------------

    def get_sentences(self, word_id: int, user_id: int | None = None) -> list[WordSentence]:
        with self.db.connect() as conn:
            rows = conn.execute(
                f"{_SENTENCE_SELECT} WHERE s.word_id = ? ORDER BY s.order_index", (self._uid(user_id), word_id)
            ).fetchall()
            return self._localize_sentences([_row_to_sentence(r) for r in rows])

    def mark_sentence_shown(self, sentence_id: int, when: datetime | None = None, user_id: int | None = None) -> None:
        """Rotation is per user: one user seeing a sentence doesn't push it
        back for the others."""
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO user_sentence_views (user_id, sentence_id, times_shown, last_shown_at) VALUES (?, ?, 1, ?) "
                "ON CONFLICT(user_id, sentence_id) DO UPDATE SET times_shown = times_shown + 1, "
                "last_shown_at = excluded.last_shown_at",
                (self._uid(user_id), sentence_id, (when or clock.now()).isoformat()),
            )
            conn.commit()

    def _sentence_by_id(self, conn, sentence_id: int) -> WordSentence | None:
        row = conn.execute(f"{_SENTENCE_SELECT} WHERE s.id = ?", (self.user_id, sentence_id)).fetchone()
        return self._localize_sentences([_row_to_sentence(row)])[0] if row else None

    def get_sentence(self, sentence_id: int) -> WordSentence | None:
        with self.db.connect() as conn:
            return self._sentence_by_id(conn, sentence_id)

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
            return self._sentence_by_id(conn, cur.lastrowid)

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
            for table in ("sentence_translations", "user_sentence_views"):
                conn.execute(
                    f"DELETE FROM {table} WHERE sentence_id IN (SELECT id FROM word_sentences WHERE source = ?)",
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

    def get_word_ids_by_english(self) -> dict[str, int]:
        """Every word of the shared dictionary: lowercased English -> id
        (content syncs)."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT id, english FROM words ORDER BY id").fetchall()
        ids: dict[str, int] = {}
        for r in rows:
            ids.setdefault(r["english"].strip().lower(), r["id"])
        return ids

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
