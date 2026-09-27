from datetime import datetime

from core.common.ai.provider import Exercise
from core.grammar import exercises as grammar_exercises
from core.grammar.models import STATUS_COMPLETED, STATUS_LEARNING, STATUS_NOT_STARTED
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


def test_correct_answers_never_complete_a_topic_automatically(db):
    repo = GrammarRepository(db)
    repo.seed_if_empty(["Topic A", "Topic B"])
    topic = repo.get_current_topic()
    for _ in range(20):
        updated = repo.record_attempt(topic.id, "fill_blank", True, datetime(2026, 1, 1))
    assert updated.status == STATUS_LEARNING
    assert repo.get_current_topic().title == "Topic A"  # still the current one


def test_wrong_answers_do_not_change_status_either(db):
    repo = GrammarRepository(db)
    repo.seed_if_empty(["Topic A"])
    topic = repo.get_current_topic()
    assert topic.status == STATUS_NOT_STARTED
    after_wrong = repo.record_attempt(topic.id, "fill_blank", False, datetime(2026, 1, 1))
    assert after_wrong.status == STATUS_LEARNING


def test_complete_topic_advances_to_the_next_topic(db):
    repo = GrammarRepository(db)
    repo.seed_if_empty(["Topic A", "Topic B"])
    topic_a = repo.get_current_topic()
    repo.record_attempt(topic_a.id, "fill_blank", True, datetime(2026, 1, 1))

    done = repo.complete_topic(topic_a.id, datetime(2026, 1, 2))
    assert done.status == STATUS_COMPLETED
    assert done.completed_at == datetime(2026, 1, 2)
    assert repo.get_current_topic().title == "Topic B"

    # practising a completed topic again does not un-complete it
    assert repo.record_attempt(topic_a.id, "fill_blank", False, datetime(2026, 1, 3)).status == STATUS_COMPLETED


def test_topic_without_curated_content_can_complete_only_after_an_attempt(db):
    repo = GrammarRepository(db)
    repo.seed_if_empty(["Topic A"])
    topic = repo.get_current_topic()
    assert not repo.can_complete(topic.id)
    repo.record_attempt(topic.id, "fill_blank", False, datetime(2026, 1, 1))
    assert repo.can_complete(topic.id)


def test_check_multiple_choice():
    exercise = Exercise(exercise_type="multiple_choice", prompt="p", options=["a", "b"], correct_index=1)
    assert grammar_exercises.check_multiple_choice(exercise, 1).correct
    assert not grammar_exercises.check_multiple_choice(exercise, 0).correct


def test_check_fill_blank_uses_fuzzy_match():
    exercise = Exercise(exercise_type="fill_blank", prompt="p", correct_answer="am")
    assert grammar_exercises.check_fill_blank(exercise, "am").correct
    assert not grammar_exercises.check_fill_blank(exercise, "is").correct
