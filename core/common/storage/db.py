import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    telegram_id INTEGER UNIQUE NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    language TEXT,  -- the language the user learns English from (core/common/i18n.py); NULL: not chosen yet
    word_levels TEXT,  -- CEFR levels of new words, e.g. "A2,B1" (core/vocab/levels.py); NULL: all levels
    rating_enabled INTEGER NOT NULL DEFAULT 1,  -- takes part in the weekly rating (SPEC.md 11.2)
    rating_sent_week DATE  -- Monday of the week the rating results last went out
);

-- Translations of content into languages other than Ukrainian (SPEC.md 5.1).
-- Ukrainian stays in the original columns (words.translation,
-- words.usage_note, word_sentences.translation); a missing row here falls back
-- to Ukrainian. Keyed by language code, so a new language is just new rows.
CREATE TABLE IF NOT EXISTS word_translations (
    word_id INTEGER NOT NULL REFERENCES words(id),
    lang TEXT NOT NULL,
    translation TEXT,
    usage_note TEXT,
    PRIMARY KEY (word_id, lang)
);

CREATE TABLE IF NOT EXISTS sentence_translations (
    sentence_id INTEGER NOT NULL REFERENCES word_sentences(id),
    lang TEXT NOT NULL,
    translation TEXT NOT NULL,
    PRIMARY KEY (sentence_id, lang)
);

CREATE TABLE IF NOT EXISTS words (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    english TEXT NOT NULL,
    translation TEXT NOT NULL,
    example TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    interval INTEGER NOT NULL DEFAULT 0,
    ease_factor REAL NOT NULL DEFAULT 2.5,
    repetitions INTEGER NOT NULL DEFAULT 0,
    due_date DATE,
    last_reviewed_at DATETIME,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    learned_at DATETIME,
    usage_note TEXT,  -- when to use this word vs a similar one (content/vocab_notes/); NULL: none
    frequency REAL,  -- Zipf frequency (content/word_frequency.json); NULL: unknown / added by hand
    level TEXT,  -- CEFR level A1..C2 (content/word_levels.json); NULL: unknown / added by hand
    UNIQUE(user_id, english COLLATE NOCASE)
);

CREATE INDEX IF NOT EXISTS idx_words_user_status ON words(user_id, status);
CREATE INDEX IF NOT EXISTS idx_words_user_due ON words(user_id, due_date);

CREATE TABLE IF NOT EXISTS review_logs (
    id INTEGER PRIMARY KEY,
    word_id INTEGER NOT NULL REFERENCES words(id),
    session_date DATE NOT NULL,
    exercise_type TEXT NOT NULL,
    quality INTEGER NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_review_logs_word ON review_logs(word_id);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    date DATE NOT NULL,
    new_word_ids TEXT NOT NULL,
    review_word_ids TEXT NOT NULL,
    stage TEXT NOT NULL,
    completed_at DATETIME,
    UNIQUE(user_id, date)
);

CREATE TABLE IF NOT EXISTS grammar_topics (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    rule_text TEXT,
    examples TEXT,
    order_index INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'not_started',
    correct_streak INTEGER NOT NULL DEFAULT 0,
    last_practiced_at DATETIME,
    content_version INTEGER,
    completed_at DATETIME
);

CREATE TABLE IF NOT EXISTS grammar_attempts (
    id INTEGER PRIMARY KEY,
    topic_id INTEGER NOT NULL REFERENCES grammar_topics(id),
    exercise_type TEXT NOT NULL,
    is_correct INTEGER NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    exercise_ref TEXT
);

-- Curated unit content, loaded from content/grammar/unit_NNN.json by
-- core/grammar/content.py. Progress lives in grammar_topics/grammar_attempts;
-- these two tables are only the (re-loadable) content itself.
CREATE TABLE IF NOT EXISTS grammar_theory (
    id INTEGER PRIMARY KEY,
    topic_id INTEGER NOT NULL REFERENCES grammar_topics(id),
    order_index INTEGER NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    title_uk TEXT,
    body_uk TEXT
);

CREATE INDEX IF NOT EXISTS idx_grammar_theory_topic ON grammar_theory(topic_id, order_index);

CREATE TABLE IF NOT EXISTS grammar_exercises (
    id INTEGER PRIMARY KEY,
    topic_id INTEGER NOT NULL REFERENCES grammar_topics(id),
    ref TEXT NOT NULL,
    order_index INTEGER NOT NULL,
    exercise_type TEXT NOT NULL,
    prompt TEXT NOT NULL,
    options TEXT,
    correct_index INTEGER,
    answers TEXT,
    explanation TEXT,
    prompt_uk TEXT,
    explanation_uk TEXT
);

CREATE INDEX IF NOT EXISTS idx_grammar_exercises_topic ON grammar_exercises(topic_id, order_index);

-- Units the user asked to go over again ("🔁 Повторення"). They come before
-- the rest of the curriculum in "▶️ Йти по програмі"; the latest request
-- (highest id) is first. A unit leaves the queue when it is marked learned.
CREATE TABLE IF NOT EXISTS grammar_review_queue (
    id INTEGER PRIMARY KEY,
    topic_id INTEGER NOT NULL UNIQUE REFERENCES grammar_topics(id),
    added_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- One active pack of 20 words per user at a time (SPEC.md 6.1). Replaces the
-- date-keyed `sessions` table for the 4 study modes - `sessions` itself is
-- kept only for the deprecated "full cycle" mode (v:mode:full_cycle).
CREATE TABLE IF NOT EXISTS word_packs (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    word_ids TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    completed_at DATETIME
);

CREATE INDEX IF NOT EXISTS idx_word_packs_user_status ON word_packs(user_id, status);

-- Sentences for the "fill the blank" study mode (SPEC.md 6.2 #4), shown in
-- order_index order: the prepared ones come from content/vocab_sentences/
-- (source 'prepared'), the ones generated by AI once those run out are
-- stored too (source 'ai') so every sentence is paid for only once.
CREATE TABLE IF NOT EXISTS word_sentences (
    id INTEGER PRIMARY KEY,
    word_id INTEGER NOT NULL REFERENCES words(id),
    order_index INTEGER NOT NULL,
    sentence TEXT NOT NULL,
    answer TEXT NOT NULL,
    translation TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    times_shown INTEGER NOT NULL DEFAULT 0,
    last_shown_at DATETIME
);

CREATE INDEX IF NOT EXISTS idx_word_sentences_word ON word_sentences(word_id, order_index);

-- "🎯 Тренування" (SPEC.md 8). Tasks: the prepared ones come from
-- content/practice/<mode>.json (source 'prepared', key = the file's id),
-- the ones the AI generated once a file was used up are stored too (source
-- 'ai') so every task is paid for only once. payload: JSON, format per mode.
CREATE TABLE IF NOT EXISTS practice_tasks (
    id INTEGER PRIMARY KEY,
    mode TEXT NOT NULL,
    key TEXT NOT NULL,
    payload TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(mode, key)
);

-- A row = the task was answered at least once (so it is no longer "new").
-- in_mistakes: the task is in "🔁 Робота над помилками"; mistake_streak:
-- correct answers in a row since it got there.
CREATE TABLE IF NOT EXISTS practice_progress (
    user_id INTEGER NOT NULL REFERENCES users(id),
    task_id INTEGER NOT NULL REFERENCES practice_tasks(id),
    correct_count INTEGER NOT NULL DEFAULT 0,
    wrong_count INTEGER NOT NULL DEFAULT 0,
    in_mistakes INTEGER NOT NULL DEFAULT 0,
    mistake_streak INTEGER NOT NULL DEFAULT 0,
    last_answered_at DATETIME,
    PRIMARY KEY (user_id, task_id)
);

CREATE INDEX IF NOT EXISTS idx_practice_progress_mistakes ON practice_progress(user_id, in_mistakes);

CREATE TABLE IF NOT EXISTS practice_stats (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    rounds_played INTEGER NOT NULL DEFAULT 0,
    blitz_best INTEGER NOT NULL DEFAULT 0,
    last_played_at DATETIME
);

-- Stats of the old practice formats (quick round, guess the word, ...),
-- replaced by practice_stats; kept only so old databases stay as they were.
CREATE TABLE IF NOT EXISTS game_stats (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    best_score INTEGER NOT NULL DEFAULT 0,
    total_rounds INTEGER NOT NULL DEFAULT 0,
    last_played_at DATETIME
);

-- Professional terms from video transcripts (content/professional_terms/).
-- Separate from `words`; studied in "💼 Терміни" (SPEC.md 6.5).
-- status: 'new' | 'learned' ("✅ Знаю" in the terms cards).
CREATE TABLE IF NOT EXISTS professional_terms (
    id INTEGER PRIMARY KEY,
    term_ru TEXT NOT NULL UNIQUE,
    term_uk TEXT,  -- shown to the user (the course was in Russian; v1.1)
    term_en TEXT NOT NULL,
    context TEXT,
    source TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_professional_terms_status ON professional_terms(status);

CREATE TABLE IF NOT EXISTS notification_settings (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    interval_hours INTEGER NOT NULL DEFAULT 3,
    quiet_hours_start INTEGER NOT NULL DEFAULT 22,
    quiet_hours_end INTEGER NOT NULL DEFAULT 9,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_sent_at DATETIME,
    streak_reminder_enabled INTEGER NOT NULL DEFAULT 1,
    streak_reminder_hour INTEGER NOT NULL DEFAULT 19,
    streak_reminded_on DATE
);

-- Motivation (SPEC.md 11.1): a day with at least one answered task, and
-- medals for streak milestones (awarded once, ever).
CREATE TABLE IF NOT EXISTS daily_activity (
    user_id INTEGER NOT NULL REFERENCES users(id),
    date DATE NOT NULL,
    answers INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, date)
);

-- "📝 Письмо" (SPEC.md 8.1): every text the user wrote, with the AI review
-- (JSON) and the total score; NULL score when the review failed.
CREATE TABLE IF NOT EXISTS writing_submissions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL,
    topic TEXT NOT NULL,
    target_words TEXT NOT NULL,
    text TEXT NOT NULL,
    word_count INTEGER NOT NULL,
    score_total INTEGER,
    level TEXT,
    review TEXT,
    created_at DATETIME NOT NULL
);

-- Several users (SPEC.md 4.3): the content tables above (words,
-- word_sentences, grammar_*, practice_tasks, professional_terms) are shared
-- by everybody; what each user did with them lives in the user_* tables
-- below. The progress columns still present on the content tables
-- (words.status/interval/..., grammar_topics.status/..., professional_terms.status,
-- word_sentences.times_shown/...) are the pre-multi-user copies: migrated into
-- these tables once (db._migrate_to_per_user_progress) and no longer read.

-- A user's SRS state of a word. No row = the word is still new for them.
-- Lexi Reader link (SPEC.md 5.4): one personal key per user (only its
-- SHA-256 is stored), issued with /reader; and every time the user sends a
-- word from a book - also when the word was already theirs.
CREATE TABLE IF NOT EXISTS reader_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    last_used_at DATETIME
);

CREATE TABLE IF NOT EXISTS word_encounters (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    word_id INTEGER NOT NULL REFERENCES words(id),
    source TEXT NOT NULL,
    book TEXT,
    sentence TEXT,
    sentence_translation TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_word_encounters_user_word ON word_encounters(user_id, word_id);

CREATE TABLE IF NOT EXISTS user_words (
    user_id INTEGER NOT NULL REFERENCES users(id),
    word_id INTEGER NOT NULL REFERENCES words(id),
    status TEXT NOT NULL DEFAULT 'new',
    interval INTEGER NOT NULL DEFAULT 0,
    ease_factor REAL NOT NULL DEFAULT 2.5,
    repetitions INTEGER NOT NULL DEFAULT 0,
    due_date DATE,
    last_reviewed_at DATETIME,
    learned_at DATETIME,
    added_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    -- When the user asked for this word (added it by hand or from Lexi
    -- Reader): such words open the next packs, the latest first.
    requested_at DATETIME,
    -- First "learned" mark; learned_at is re-stamped when a pack repeats the word.
    first_learned_at DATETIME,
    PRIMARY KEY (user_id, word_id)
);

CREATE INDEX IF NOT EXISTS idx_user_words_user_status ON user_words(user_id, status);

-- How often a user saw a "fill the blank" sentence (rotation, core/vocab/sentences.py).
CREATE TABLE IF NOT EXISTS user_sentence_views (
    user_id INTEGER NOT NULL REFERENCES users(id),
    sentence_id INTEGER NOT NULL REFERENCES word_sentences(id),
    times_shown INTEGER NOT NULL DEFAULT 0,
    last_shown_at DATETIME,
    PRIMARY KEY (user_id, sentence_id)
);

-- A user's progress in a grammar unit. No row = not started.
CREATE TABLE IF NOT EXISTS user_grammar_topics (
    user_id INTEGER NOT NULL REFERENCES users(id),
    topic_id INTEGER NOT NULL REFERENCES grammar_topics(id),
    status TEXT NOT NULL DEFAULT 'not_started',
    correct_streak INTEGER NOT NULL DEFAULT 0,
    last_practiced_at DATETIME,
    completed_at DATETIME,
    repeat_queue TEXT,  -- JSON list of refs left in a repeat pass, NULL: none
    PRIMARY KEY (user_id, topic_id)
);

-- Per-user "🔁 Повторення" queue (replaces grammar_review_queue).
CREATE TABLE IF NOT EXISTS user_grammar_review_queue (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    topic_id INTEGER NOT NULL REFERENCES grammar_topics(id),
    added_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, topic_id)
);

-- "💼 Терміни": terms a user marked "✅ Знаю". No row = new.
CREATE TABLE IF NOT EXISTS user_terms (
    user_id INTEGER NOT NULL REFERENCES users(id),
    term_id INTEGER NOT NULL REFERENCES professional_terms(id),
    status TEXT NOT NULL,
    PRIMARY KEY (user_id, term_id)
);

-- People the owner let in from the bot (an access request, SPEC.md 4.3);
-- besides them: the owner and ALLOWED_TELEGRAM_USER_IDS from .env.
CREATE TABLE IF NOT EXISTS allowed_users (
    telegram_id INTEGER PRIMARY KEY,
    name TEXT,
    added_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS achievements (
    user_id INTEGER NOT NULL REFERENCES users(id),
    code TEXT NOT NULL,
    achieved_at DATETIME NOT NULL,
    PRIMARY KEY (user_id, code)
);
"""

# Columns added after the first release. `CREATE TABLE IF NOT EXISTS` never
# alters a table that already exists, so databases created earlier (the real
# data/lexi.db) get these via ALTER TABLE in init_schema.
_ADDED_COLUMNS = [
    ("users", "language", "TEXT"),
    ("users", "name", "TEXT"),  # Telegram name, for the owner's user list
    # 1: the shared word base everybody learns; 0: a word somebody added by
    # hand - in the dictionary for everyone, in the packs only of who added it
    ("words", "is_base", "INTEGER NOT NULL DEFAULT 1"),
    ("review_logs", "user_id", "INTEGER"),
    ("grammar_attempts", "user_id", "INTEGER"),
    ("words", "learned_at", "DATETIME"),
    ("words", "frequency", "REAL"),
    ("words", "level", "TEXT"),
    ("users", "word_levels", "TEXT"),
    # weekly rating (SPEC.md 11.2): takes part; Monday of the week the results last went out
    ("users", "rating_enabled", "INTEGER NOT NULL DEFAULT 1"),
    ("users", "rating_sent_week", "DATE"),
    ("user_words", "first_learned_at", "DATETIME"),
    ("words", "usage_note", "TEXT"),
    ("word_sentences", "times_shown", "INTEGER NOT NULL DEFAULT 0"),
    ("word_sentences", "last_shown_at", "DATETIME"),
    ("professional_terms", "term_uk", "TEXT"),
    ("notification_settings", "streak_reminder_enabled", "INTEGER NOT NULL DEFAULT 1"),
    ("notification_settings", "streak_reminder_hour", "INTEGER NOT NULL DEFAULT 19"),
    ("notification_settings", "streak_reminded_on", "DATE"),
    ("grammar_topics", "content_version", "INTEGER"),
    ("grammar_topics", "completed_at", "DATETIME"),
    ("grammar_theory", "title_uk", "TEXT"),
    ("grammar_theory", "body_uk", "TEXT"),
    ("grammar_exercises", "prompt_uk", "TEXT"),
    ("grammar_exercises", "explanation_uk", "TEXT"),
    ("grammar_attempts", "exercise_ref", "TEXT"),
    ("grammar_exercises", "matching", "TEXT"),  # JSON: items, item_start, items_uk, options_uk
    ("grammar_attempts", "given_answer", "TEXT"),  # what the user answered (NULL: "не знаю")
    ("grammar_topics", "repeat_queue", "TEXT"),
    # JSON {lang: {field: text}} - the *_uk fields in other languages (SPEC.md 5.1)
    ("grammar_theory", "translations", "TEXT"),
    ("grammar_exercises", "translations", "TEXT"),
    ("practice_tasks", "translations", "TEXT"),  # JSON {lang: {field: text}}, see core/practice/translations.py
    ("user_words", "requested_at", "DATETIME"),  # see SCHEMA_SQL; backfilled from hand-added words
]


class Database:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            conn.executescript(SCHEMA_SQL)
            for table, column, column_type in _ADDED_COLUMNS:
                existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
                if column not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")
                    if (table, column) == ("users", "language"):
                        # users from before languages existed learned from Ukrainian
                        conn.execute("UPDATE users SET language = 'uk'")
                    if (table, column) == ("user_words", "requested_at"):
                        # words added by hand before the column existed count as requested then
                        conn.execute(
                            "UPDATE user_words SET requested_at = added_at WHERE word_id IN "
                            "(SELECT id FROM words WHERE is_base = 0 AND words.user_id = user_words.user_id)")
            if "users" in tables and "user_words" not in tables:  # a database from before SPEC.md 4.3
                _migrate_to_per_user_progress(conn)
            conn.commit()


def _migrate_to_per_user_progress(conn) -> None:
    """One-time move of a single-user database to per-user progress (SPEC.md
    4.3): everything learned so far belongs to the user who owned the words
    (the only user there was). The old columns are left as they were."""
    conn.execute(
        "INSERT OR IGNORE INTO user_words (user_id, word_id, status, interval, ease_factor, repetitions, "
        "due_date, last_reviewed_at, learned_at, added_at) "
        "SELECT user_id, id, status, interval, ease_factor, repetitions, due_date, last_reviewed_at, "
        "learned_at, created_at FROM words "
        "WHERE status != 'new' OR learned_at IS NOT NULL OR repetitions > 0 OR due_date IS NOT NULL "
        "OR last_reviewed_at IS NOT NULL"
    )
    conn.execute(
        "UPDATE review_logs SET user_id = (SELECT user_id FROM words WHERE words.id = review_logs.word_id) "
        "WHERE user_id IS NULL"
    )
    conn.execute(
        "INSERT OR IGNORE INTO user_sentence_views (user_id, sentence_id, times_shown, last_shown_at) "
        "SELECT w.user_id, s.id, s.times_shown, s.last_shown_at FROM word_sentences s "
        "JOIN words w ON w.id = s.word_id WHERE s.times_shown > 0 OR s.last_shown_at IS NOT NULL"
    )
    owner = conn.execute("SELECT MIN(id) AS id FROM users").fetchone()["id"]
    if owner is None:
        return
    conn.execute(
        "INSERT OR IGNORE INTO user_grammar_topics (user_id, topic_id, status, correct_streak, "
        "last_practiced_at, completed_at, repeat_queue) "
        "SELECT ?, id, status, correct_streak, last_practiced_at, completed_at, repeat_queue FROM grammar_topics "
        "WHERE status != 'not_started' OR correct_streak > 0 OR last_practiced_at IS NOT NULL "
        "OR completed_at IS NOT NULL OR repeat_queue IS NOT NULL",
        (owner,),
    )
    conn.execute("UPDATE grammar_attempts SET user_id = ? WHERE user_id IS NULL", (owner,))
    conn.execute(
        "INSERT OR IGNORE INTO user_grammar_review_queue (id, user_id, topic_id, added_at) "
        "SELECT id, ?, topic_id, added_at FROM grammar_review_queue",
        (owner,),
    )
    conn.execute(
        "INSERT OR IGNORE INTO user_terms (user_id, term_id, status) "
        "SELECT ?, id, status FROM professional_terms WHERE status != 'new'",
        (owner,),
    )
