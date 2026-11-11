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


def test_check_write_answer_rejects_a_misspelling():
    # v1.1 (user request): spelling counts in vocabulary. Replaces the old
    # "tolerates small typo" test - the 0.85 similarity ratio accepted
    # "patince" for "patience".
    assert not exercises.check_write_answer("patince", "patience")
    assert not exercises.check_write_answer("прийняти рішеня", "прийняти рішення")


def test_check_write_answer_still_forgives_formatting():
    assert exercises.check_write_answer("Patience.", "patience")
    assert exercises.check_write_answer("don’t", "don't")
    assert exercises.check_write_answer("  look   up ", "look up")


def test_grade_write_answer_marks_one_letter_slip_as_near():
    assert exercises.grade_write_answer("patince", ["patience"]) == ("near", "patience")
    assert exercises.grade_write_answer("teh", ["the"]) == ("near", "the")  # swapped letters = 1 slip


def test_grade_write_answer_wrong_word_is_wrong_not_near():
    assert exercises.grade_write_answer("cat", ["dog"])[0] == "wrong"
    assert exercises.grade_write_answer("patent", ["patience"])[0] == "wrong"


def test_grade_write_answer_any_accepted_spelling_counts():
    assert exercises.grade_write_answer("response", ["answer", "response"]) == ("correct", "response")


def test_spelling_hint_names_the_missing_letter():
    from core.common.text_match import spelling_hint

    assert spelling_hint("patince", "patience") == "пропущено «e»"
    assert spelling_hint("recieve", "receive") != ""


def test_check_write_answer_rejects_wrong_word():
    assert not exercises.check_write_answer("бувай", "привіт")


def test_check_write_answer_rejects_empty_input():
    assert not exercises.check_write_answer("   ", "привіт")


def test_group_words_for_sentences(db):
    repo = VocabRepository(db)
    words = [repo.add_word(1, f"w{i}", f"t{i}") for i in range(12)]
    groups = exercises.group_words_for_sentences(words)
    assert [len(g) for g in groups] == [5, 5, 2]
