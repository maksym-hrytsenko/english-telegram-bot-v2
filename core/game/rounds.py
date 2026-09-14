import random
from dataclasses import dataclass

from core.common.text_match import fuzzy_match
from core.vocab.exercises import build_multiple_choice_options
from core.vocab.models import Word
from core.vocab.repository import VocabRepository

QUICK_ROUND_WORD_COUNT = 10
FAST_ANSWER_SECONDS = 5
OK_ANSWER_SECONDS = 10
BASE_POINTS = 10
FAST_BONUS = 5
OK_BONUS = 2


@dataclass
class QuickRoundQuestion:
    word: Word
    options: list[str]
    correct_index: int


def build_quick_round(
    vocab_repo: VocabRepository, user_id: int, count: int = QUICK_ROUND_WORD_COUNT
) -> list[QuickRoundQuestion]:
    """10 random words of any status, multiple choice - does not touch SRS
    state at all (see check_answer callers: no review_logs/due_date writes)."""
    words = vocab_repo.get_random_words(user_id, count)
    questions = []
    for word in words:
        options, correct_index = build_multiple_choice_options(vocab_repo, word)
        questions.append(QuickRoundQuestion(word=word, options=options, correct_index=correct_index))
    return questions


def score_answer(correct: bool, elapsed_seconds: float) -> int:
    if not correct:
        return 0
    points = BASE_POINTS
    if elapsed_seconds <= FAST_ANSWER_SECONDS:
        points += FAST_BONUS
    elif elapsed_seconds <= OK_ANSWER_SECONDS:
        points += OK_BONUS
    return points


def pick_guess_word_target(vocab_repo: VocabRepository, user_id: int) -> Word | None:
    return vocab_repo.get_random_word(user_id)


def check_guess(answer: str, word: Word) -> bool:
    return fuzzy_match(answer, word.english)


@dataclass
class TrueFalsePair:
    word: Word
    shown_translation: str
    is_correct: bool


def build_true_false_round(
    vocab_repo: VocabRepository, user_id: int, count: int = QUICK_ROUND_WORD_COUNT
) -> list["TrueFalsePair"]:
    """For each random word, a coin flip decides whether to show its real
    translation or one borrowed from another word - the user answers yes/no."""
    words = vocab_repo.get_random_words(user_id, count)
    pairs = []
    for word in words:
        if random.random() < 0.5:
            distractors = vocab_repo.get_random_translations(
                user_id, exclude_word_id=word.id, exclude_translation=word.translation, limit=1
            )
            if distractors:
                pairs.append(TrueFalsePair(word=word, shown_translation=distractors[0], is_correct=False))
                continue
        pairs.append(TrueFalsePair(word=word, shown_translation=word.translation, is_correct=True))
    return pairs
