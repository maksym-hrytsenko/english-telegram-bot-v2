import random

from core.common.text_match import CORRECT, NEAR, WRONG, exact_match, grade_answer
from core.vocab.models import Word
from core.vocab.repository import VocabRepository

MC_DISTRACTOR_COUNT = 3
SENTENCE_GROUP_SIZE = 5


def build_multiple_choice_options(repo: VocabRepository, word: Word) -> tuple[list[str], int]:
    """Returns (options, correct_index). Distractors are random translations
    of the user's other words, per SPEC.md section 6 (no similarity criteria in v1)."""
    distractors = repo.get_random_translations(
        word.user_id,
        exclude_word_id=word.id,
        exclude_translation=word.translation,
        limit=MC_DISTRACTOR_COUNT,
    )
    options = distractors + [word.translation]
    random.shuffle(options)
    return options, options.index(word.translation)


def check_write_answer(user_answer: str, correct_translation: str) -> bool:
    """Spelling must be exact (formatting aside) - see core/common/text_match."""
    return exact_match(user_answer, correct_translation)


def grade_write_answer(user_answer: str, accepted: list[str]) -> tuple[str, str | None]:
    """Best grade of the answer against any accepted spelling, plus the
    spelling it was closest to when it's a near miss."""
    best, closest = WRONG, None
    for expected in accepted:
        grade = grade_answer(user_answer, expected)
        if grade == CORRECT:
            return CORRECT, expected
        if grade == NEAR and best == WRONG:
            best, closest = NEAR, expected
    return best, closest


def group_words_for_sentences(words: list[Word], group_size: int = SENTENCE_GROUP_SIZE) -> list[list[Word]]:
    return [words[i : i + group_size] for i in range(0, len(words), group_size)]
