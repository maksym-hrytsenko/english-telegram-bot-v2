from datetime import date, datetime

from core.vocab.models import STATUS_LEARNING
from core.vocab.repository import VocabRepository
from core.vocab.session import build_session_word_pools, get_or_create_today_session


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


def test_session_pools_bootstrap_from_new_words_on_day_one(db):
    repo = VocabRepository(db)
    for i in range(20):
        repo.add_word(1, f"word{i}", f"tr{i}")
    new_pool, review_pool = build_session_word_pools(repo, 1, date(2026, 1, 1))
    assert len(review_pool) == 10
    assert len(new_pool) == 10
    assert set(w.id for w in new_pool).isdisjoint(w.id for w in review_pool)


def test_session_pools_small_vocab_borrows_everything_into_review(db):
    repo = VocabRepository(db)
    for i in range(6):
        repo.add_word(1, f"word{i}", f"tr{i}")
    new_pool, review_pool = build_session_word_pools(repo, 1, date(2026, 1, 1))
    assert len(review_pool) == 6
    assert len(new_pool) == 0


def test_session_pools_prioritize_due_words_by_ease_factor(db):
    repo = VocabRepository(db)
    words = [repo.add_word(1, f"word{i}", f"tr{i}") for i in range(20)]
    today = date(2026, 1, 10)
    for w in words[:5]:
        repo.update_srs_fields(
            w.id,
            interval=1,
            ease_factor=1.3,
            repetitions=1,
            due_date=today,
            status=STATUS_LEARNING,
            last_reviewed_at=datetime(2026, 1, 9),
        )
    new_pool, review_pool = build_session_word_pools(repo, 1, today)
    review_ids = {w.id for w in review_pool}
    assert all(w.id in review_ids for w in words[:5])
    assert len(review_pool) == 10
    assert len(new_pool) == 10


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
