from datetime import datetime

from core.common.ai.provider import Exercise
from core.grammar import exercises as grammar_exercises
from core.grammar.models import MASTERY_STREAK, STATUS_LEARNING, STATUS_MASTERED, STATUS_NOT_STARTED
from core.grammar.repository import GrammarRepository
from core.grammar.topics import CURATED_TOPICS


def test_seed_if_empty_is_idempotent(db):
    repo = GrammarRepository(db)
    repo.seed_if_empty(CURATED_TOPICS)
    repo.seed_if_empty(["Should not be inserted"])
    with db.connect() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM grammar_topics").fetchone()["c"]
    assert count == len(CURATED_TOPICS)


def test_get_current_topic_defaults_to_first_not_started(db):
    repo = GrammarRepository(db)
    repo.seed_if_empty(CURATED_TOPICS)
    topic = repo.get_current_topic()
    assert topic.title == CURATED_TOPICS[0]
    assert topic.status == STATUS_NOT_STARTED


def test_mastery_after_five_correct_in_a_row(db):
    repo = GrammarRepository(db)
    repo.seed_if_empty(["Topic A"])
    topic = repo.get_current_topic()
    for _ in range(MASTERY_STREAK - 1):
        updated = repo.record_attempt(topic.id, "fill_blank", True, datetime(2026, 1, 1))
        assert updated.status == STATUS_LEARNING
    final = repo.record_attempt(topic.id, "fill_blank", True, datetime(2026, 1, 1))
    assert final.status == STATUS_MASTERED
    assert final.correct_streak == MASTERY_STREAK


def test_wrong_answer_resets_streak_and_status(db):
    repo = GrammarRepository(db)
    repo.seed_if_empty(["Topic A"])
    topic = repo.get_current_topic()
    repo.record_attempt(topic.id, "fill_blank", True, datetime(2026, 1, 1))
    repo.record_attempt(topic.id, "fill_blank", True, datetime(2026, 1, 1))
    after_wrong = repo.record_attempt(topic.id, "fill_blank", False, datetime(2026, 1, 1))
    assert after_wrong.correct_streak == 0
    assert after_wrong.status == STATUS_LEARNING


def test_current_topic_advances_once_mastered(db):
    repo = GrammarRepository(db)
    repo.seed_if_empty(["Topic A", "Topic B"])
    topic_a = repo.get_current_topic()
    assert topic_a.title == "Topic A"
    for _ in range(MASTERY_STREAK):
        repo.record_attempt(topic_a.id, "fill_blank", True, datetime(2026, 1, 1))
    assert repo.get_current_topic().title == "Topic B"


def test_check_multiple_choice():
    exercise = Exercise(exercise_type="multiple_choice", prompt="p", options=["a", "b"], correct_index=1)
    assert grammar_exercises.check_multiple_choice(exercise, 1).correct
    assert not grammar_exercises.check_multiple_choice(exercise, 0).correct


def test_check_fill_blank_uses_fuzzy_match():
    exercise = Exercise(exercise_type="fill_blank", prompt="p", correct_answer="am")
    assert grammar_exercises.check_fill_blank(exercise, "am").correct
    assert not grammar_exercises.check_fill_blank(exercise, "is").correct
