import sqlite3
from datetime import date, datetime

from core.common.storage.db import Database
from core.vocab.models import STATUS_LEARNING
from core.vocab.repository import VocabRepository
from core.vocab.session import build_daily_pack, get_or_create_active_pack, get_or_create_today_session


def test_word_exists_is_case_insensitive(db):
    repo = VocabRepository(db)
    repo.add_word(1, "Hello", "привіт")
    assert repo.word_exists(1, "hello")
    assert repo.word_exists(1, "HELLO")
    assert not repo.word_exists(1, "world")


def test_get_words_by_ids_preserves_requested_order(db):
    repo = VocabRepository(db)
    a = repo.add_word(1, "a", "a-tr")
    b = repo.add_word(1, "b", "b-tr")
    c = repo.add_word(1, "c", "c-tr")
    result = repo.get_words_by_ids([c.id, a.id, b.id])
    assert [w.english for w in result] == ["c", "a", "b"]


def test_daily_pack_is_ten_new_plus_ten_random_learned(db):
    repo = VocabRepository(db)
    words = [repo.add_word(1, f"word{i}", f"tr{i}") for i in range(40)]
    learned_ids = {w.id for w in words[20:35]}
    for wid in learned_ids:
        repo.set_learned(wid, True)

    new_pool, learned_pool = build_daily_pack(repo, 1)

    assert [w.id for w in new_pool] == [w.id for w in words[:10]]
    assert len(learned_pool) == 10
    assert {w.id for w in learned_pool} <= learned_ids


def test_daily_pack_without_learned_words_is_only_new_ones(db):
    repo = VocabRepository(db)
    for i in range(20):
        repo.add_word(1, f"word{i}", f"tr{i}")
    new_pool, learned_pool = build_daily_pack(repo, 1)
    assert len(new_pool) == 10
    assert learned_pool == []


def test_daily_pack_keeps_unlearned_words_until_marked_learned(db):
    repo = VocabRepository(db)
    words = [repo.add_word(1, f"word{i}", f"tr{i}") for i in range(25)]

    first, _ = build_daily_pack(repo, 1)
    second, _ = build_daily_pack(repo, 1)
    assert [w.id for w in first] == [w.id for w in second]

    repo.set_learned(first[0].id, True)
    third, learned = build_daily_pack(repo, 1)
    assert first[0].id not in {w.id for w in third}
    assert third[-1].id == words[10].id  # the freed slot is filled by the next new word
    assert [w.id for w in learned] == [first[0].id]


def test_set_learned_can_be_undone_and_is_counted(db):
    repo = VocabRepository(db)
    w = repo.add_word(1, "a", "a")
    assert not w.is_learned
    repo.set_learned(w.id, True)
    assert repo.get_word(w.id).is_learned
    assert repo.count_learned(1) == 1
    repo.set_learned(w.id, False)
    assert not repo.get_word(w.id).is_learned
    assert repo.count_learned(1) == 0


def test_init_schema_adds_learned_at_to_a_pre_existing_words_table(tmp_path):
    path = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, telegram_id INTEGER UNIQUE NOT NULL, "
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP);"
        "CREATE TABLE words (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, english TEXT NOT NULL, "
        "translation TEXT NOT NULL, example TEXT, status TEXT NOT NULL DEFAULT 'new', "
        "interval INTEGER NOT NULL DEFAULT 0, ease_factor REAL NOT NULL DEFAULT 2.5, "
        "repetitions INTEGER NOT NULL DEFAULT 0, due_date DATE, last_reviewed_at DATETIME, "
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP);"
        "INSERT INTO users (id, telegram_id) VALUES (1, 1);"
        "INSERT INTO words (user_id, english, translation) VALUES (1, 'old', 'старе');"
    )
    conn.commit()
    conn.close()

    database = Database(path)
    database.init_schema()
    database.init_schema()  # idempotent

    repo = VocabRepository(database)
    word = repo.get_unlearned_words(1, limit=5)[0]
    assert word.english == "old"
    assert not word.is_learned


def test_get_or_create_today_session_is_idempotent(db):
    repo = VocabRepository(db)
    for i in range(12):
        repo.add_word(1, f"w{i}", f"t{i}")
    s1 = get_or_create_today_session(repo, 1)
    s2 = get_or_create_today_session(repo, 1)
    assert s1.id == s2.id


def test_recent_accuracy(db):
    repo = VocabRepository(db)
    w = repo.add_word(1, "x", "y")
    repo.log_review(w.id, date(2026, 1, 1), "multiple_choice", 5)
    repo.log_review(w.id, date(2026, 1, 1), "write", 1)
    assert repo.recent_accuracy(1, 10) == 0.5


def test_recent_accuracy_with_no_logs_is_none(db):
    repo = VocabRepository(db)
    assert repo.recent_accuracy(1, 10) is None


def test_count_due(db):
    repo = VocabRepository(db)
    w1 = repo.add_word(1, "a", "a")
    w2 = repo.add_word(1, "b", "b")
    repo.update_srs_fields(
        w1.id, interval=1, ease_factor=2.5, repetitions=1,
        due_date=date(2026, 1, 1), status=STATUS_LEARNING, last_reviewed_at=datetime(2026, 1, 1),
    )
    repo.update_srs_fields(
        w2.id, interval=1, ease_factor=2.5, repetitions=1,
        due_date=date(2026, 1, 5), status=STATUS_LEARNING, last_reviewed_at=datetime(2026, 1, 1),
    )
    assert repo.count_due(1, date(2026, 1, 1)) == 1
    assert repo.count_due(1, date(2026, 1, 5)) == 2


# ----------------------------------------------------------------------
# word packs + shared progress (SPEC.md 6.1)
# ----------------------------------------------------------------------


def test_get_or_create_active_pack_is_idempotent_and_not_date_keyed(db):
    repo = VocabRepository(db)
    for i in range(12):
        repo.add_word(1, f"w{i}", f"t{i}")
    p1 = get_or_create_active_pack(repo, 1)
    p2 = get_or_create_active_pack(repo, 1)
    assert p1.id == p2.id
    assert len(p1.word_ids) == 10  # NEW_WORDS_PER_DAY cap; no learned words yet to add


def test_mark_words_learned_stamps_the_whole_list_at_once(db):
    repo = VocabRepository(db)
    words = [repo.add_word(1, f"w{i}", f"t{i}") for i in range(4)]
    assert not any(w.is_learned for w in words)

    repo.mark_words_learned([w.id for w in words[:3]])

    refreshed = [repo.get_word(w.id) for w in words]
    assert [w.is_learned for w in refreshed] == [True, True, True, False]


def test_mark_words_learned_with_an_empty_list_is_a_no_op(db):
    repo = VocabRepository(db)
    repo.mark_words_learned([])  # must not raise


def test_complete_pack_makes_get_or_create_active_pack_return_a_new_one(db):
    repo = VocabRepository(db)
    for i in range(5):
        repo.add_word(1, f"w{i}", f"t{i}")
    old_pack = get_or_create_active_pack(repo, 1)

    repo.complete_pack(old_pack.id, datetime(2026, 1, 1))

    assert repo.get_pack(old_pack.id).status == "completed"
    new_pack = get_or_create_active_pack(repo, 1)
    assert new_pack.id != old_pack.id
    assert new_pack.status == "active"


def test_get_active_pack_ignores_completed_packs(db):
    repo = VocabRepository(db)
    for i in range(3):
        repo.add_word(1, f"w{i}", f"t{i}")
    pack = get_or_create_active_pack(repo, 1)
    repo.complete_pack(pack.id, datetime(2026, 1, 1))

    assert repo.get_active_pack(1) is None


def test_current_streak_days(db):
    repo = VocabRepository(db)
    for i in range(4):
        repo.add_word(1, f"w{i}", f"t{i}")

    s1 = repo.create_session(1, date(2026, 1, 1), [1, 2], [3, 4], "reading")
    repo.mark_completed(s1.id, datetime(2026, 1, 1, 20, 0))
    s2 = repo.create_session(1, date(2026, 1, 2), [1, 2], [3, 4], "reading")
    repo.mark_completed(s2.id, datetime(2026, 1, 2, 20, 0))
    # Jan 3 has no session at all (a skipped day)
    s4 = repo.create_session(1, date(2026, 1, 4), [1, 2], [3, 4], "reading")
    repo.mark_completed(s4.id, datetime(2026, 1, 4, 20, 0))

    assert repo.current_streak_days(1, date(2026, 1, 2)) == 2
    assert repo.current_streak_days(1, date(2026, 1, 3)) == 2  # today not done yet: yesterday's streak still holds
    assert repo.current_streak_days(1, date(2026, 1, 4)) == 1  # Jan 3 gap broke the earlier streak
