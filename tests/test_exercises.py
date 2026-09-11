from core.vocab import exercises
from core.vocab.repository import VocabRepository


def test_build_multiple_choice_options_includes_correct_answer(db):
    repo = VocabRepository(db)
    target = repo.add_word(1, "cat", "кіт")
    repo.add_word(1, "dog", "пес")
    repo.add_word(1, "bird", "птах")
    repo.add_word(1, "fish", "риба")
    options, correct_index = exercises.build_multiple_choice_options(repo, target)
    assert len(options) == 4
    assert options[correct_index] == "кіт"
    assert len(set(options)) == 4


def test_build_multiple_choice_options_degrades_gracefully_with_small_vocab(db):
    repo = VocabRepository(db)
    target = repo.add_word(1, "cat", "кіт")
    repo.add_word(1, "dog", "пес")
    options, correct_index = exercises.build_multiple_choice_options(repo, target)
    assert len(options) == 2
    assert options[correct_index] == "кіт"


def test_check_write_answer_exact_match():
    assert exercises.check_write_answer("привіт", "привіт")


def test_check_write_answer_case_and_whitespace_insensitive():
    assert exercises.check_write_answer("  ПРИВІТ  ", "привіт")


def test_check_write_answer_tolerates_small_typo_in_longer_phrase():
    # a single dropped letter in a short word (e.g. "привит"/"привіт") drops
    # the ratio well below 0.85 - the tolerance is proportional, so it only
    # meaningfully kicks in for longer answers.
    assert exercises.check_write_answer("прийняти рішеня", "прийняти рішення")


def test_check_write_answer_rejects_wrong_word():
    assert not exercises.check_write_answer("бувай", "привіт")


def test_check_write_answer_rejects_empty_input():
    assert not exercises.check_write_answer("   ", "привіт")


def test_group_words_for_sentences(db):
    repo = VocabRepository(db)
    words = [repo.add_word(1, f"w{i}", f"t{i}") for i in range(12)]
    groups = exercises.group_words_for_sentences(words)
    assert [len(g) for g in groups] == [5, 5, 2]
