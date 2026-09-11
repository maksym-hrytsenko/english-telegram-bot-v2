from datetime import datetime

from core.game import rounds
from core.game.repository import GameRepository
from core.vocab.models import Word
from core.vocab.repository import VocabRepository


def _word(id=1, english="hello", translation="привіт"):
    return Word(
        id=id, user_id=1, english=english, translation=translation, example=None,
        status="new", interval=0, ease_factor=2.5, repetitions=0,
        due_date=None, last_reviewed_at=None, created_at=None,
    )


def test_build_quick_round_uses_up_to_ten_words(db):
    repo = VocabRepository(db)
    for i in range(15):
        repo.add_word(1, f"w{i}", f"t{i}")
    questions = rounds.build_quick_round(repo, 1)
    assert len(questions) == 10
    for q in questions:
        assert q.options[q.correct_index] == q.word.translation


def test_build_quick_round_caps_at_available_words(db):
    repo = VocabRepository(db)
    for i in range(4):
        repo.add_word(1, f"w{i}", f"t{i}")
    questions = rounds.build_quick_round(repo, 1)
    assert len(questions) == 4


def test_score_answer_speed_tiers():
    assert rounds.score_answer(False, 1.0) == 0
    assert rounds.score_answer(True, 2.0) == rounds.BASE_POINTS + rounds.FAST_BONUS
    assert rounds.score_answer(True, 7.0) == rounds.BASE_POINTS + rounds.OK_BONUS
    assert rounds.score_answer(True, 20.0) == rounds.BASE_POINTS


def test_check_guess_is_case_insensitive():
    word = _word()
    assert rounds.check_guess("Hello", word)
    assert not rounds.check_guess("bye", word)


def test_record_round_tracks_best_score_and_total_rounds(db):
    repo = GameRepository(db)
    repo.record_round(1, 50, datetime(2026, 1, 1))
    stats = repo.record_round(1, 30, datetime(2026, 1, 2))
    assert stats.best_score == 50
    assert stats.total_rounds == 2

    stats = repo.record_round(1, 80, datetime(2026, 1, 3))
    assert stats.best_score == 80
    assert stats.total_rounds == 3
