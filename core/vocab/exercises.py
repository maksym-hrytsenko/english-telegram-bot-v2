import random

from core.common.text_match import fuzzy_match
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
    return fuzzy_match(user_answer, correct_translation)


def group_words_for_sentences(words: list[Word], group_size: int = SENTENCE_GROUP_SIZE) -> list[list[Word]]:
    return [words[i : i + group_size] for i in range(0, len(words), group_size)]
