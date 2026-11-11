import json
import re
from datetime import datetime

import pytest

from core.grammar import exercises as grammar_exercises
from core.grammar.content import CONTENT_DIR, ContentError, load_unit_file, sync_content
from core.grammar.models import GrammarExercise
from core.grammar.repository import GrammarRepository
from core.grammar.topics import CURATED_TOPICS

UNIT_FILES = sorted(CONTENT_DIR.glob("unit_*.json"))


def _unit_dict(**overrides) -> dict:
    unit = {
        "unit": 1,
        "title": "Present continuous",
        "version": 1,
        "theory": [
            {"title": "Rule", "body": "am / is / are + -ing", "title_uk": "Правило", "body_uk": "am / is / are + -ing"}
        ],
        "exercises": [
            {
                "ref": "1.1",
                "type": "fill_blank",
                "prompt": "She ___ (sleep).",
                "answers": ["is sleeping"],
                "prompt_uk": "Вона ___ (sleep).",
                "explanation_uk": "Present continuous.",
            },
            {
                "ref": "1.2",
                "type": "multiple_choice",
                "prompt": "Pick",
                "options": ["a", "b"],
                "correct_index": 1,
            },
        ],
    }
    unit.update(overrides)
    return unit


def _write(tmp_path, data, name="unit_001.json"):
    path = tmp_path / name
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


# ----------------------------------------------------------------------
# QA of the content files that ship with the bot
# ----------------------------------------------------------------------


def test_every_curriculum_unit_ships():
    assert [p.name for p in UNIT_FILES] == [f"unit_{n:03}.json" for n in range(1, len(CURATED_TOPICS) + 1)]


@pytest.mark.parametrize("path", UNIT_FILES, ids=lambda p: p.name)
def test_shipped_unit_file_is_valid_and_matches_curriculum(path):
    content = load_unit_file(path)
    assert content.title == CURATED_TOPICS[content.unit - 1]


@pytest.mark.parametrize("path", UNIT_FILES, ids=lambda p: p.name)
def test_every_listed_answer_is_accepted_by_the_checker(path):
    """Catches authoring slips: an answer that its own checker rejects."""
    for exercise in load_unit_file(path).exercises:
        if exercise.exercise_type == "multiple_choice":
            assert grammar_exercises.check_curated_choice(exercise, exercise.correct_index).correct
            wrong = [i for i in range(len(exercise.options)) if i != exercise.correct_index]
            assert not any(grammar_exercises.check_curated_choice(exercise, i).correct for i in wrong)
        elif exercise.exercise_type == "matching":
            key = grammar_exercises.matching_answer_key(exercise)
            assert grammar_exercises.check_matching(exercise, key).correct, exercise.ref
        else:
            for answer in exercise.answers:
                assert grammar_exercises.check_curated_text(exercise, answer).correct, (
                    exercise.ref,
                    answer,
                )


_CYRILLIC = re.compile("[а-яіїєґА-ЯІЇЄҐ]")


@pytest.mark.parametrize("path", UNIT_FILES, ids=lambda p: p.name)
def test_default_text_is_english_and_every_item_has_a_ukrainian_translation(path):
    content = load_unit_file(path)
    for block in content.theory:
        assert not _CYRILLIC.search(block.title + block.body), block.title
        assert block.title_uk and block.body_uk, block.title
        assert _CYRILLIC.search(block.body_uk), block.title
    for exercise in content.exercises:
        english = exercise.prompt + (exercise.explanation or "") + "".join(exercise.options or [])
        english += "".join(exercise.items or [])
        assert not _CYRILLIC.search(english), exercise.ref
        if exercise.exercise_type == "matching":
            assert exercise.items_uk and exercise.options_uk, exercise.ref
        assert exercise.prompt_uk, exercise.ref
        assert exercise.explanation_uk or not exercise.explanation, exercise.ref
        assert _CYRILLIC.search(exercise.prompt_uk), exercise.ref


# ----------------------------------------------------------------------
# loader validation
# ----------------------------------------------------------------------


def test_load_valid_unit(tmp_path):
    content = load_unit_file(_write(tmp_path, _unit_dict()))
    assert (content.unit, content.version) == (1, 1)
    assert [e.ref for e in content.exercises] == ["1.1", "1.2"]
    assert content.exercises[1].answers == ["b"]


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda d: d.update(unit=2), "unit"),
        (lambda d: d.update(version=0), "version"),
        (lambda d: d.update(theory=[]), "theory"),
        (lambda d: d.update(exercises=[]), "exercises"),
        (lambda d: d["theory"][0].update(body="snake_case"), "Markdown"),
        (lambda d: d["theory"][0].update(body="*unbalanced"), "unbalanced"),
        (lambda d: d["exercises"][0].update(prompt="no blank here"), "___"),
        (lambda d: d["exercises"][0].update(answers=[]), "answers"),
        (lambda d: d["exercises"][0].update(type="essay"), "type"),
        (lambda d: d["exercises"][1].update(correct_index=5), "correct_index"),
        (lambda d: d["exercises"][1].update(ref="1.1"), "duplicate"),
        (lambda d: d["exercises"][1].update(ref="1:2"), "callback"),
        (lambda d: d["theory"][0].pop("title_uk"), "go together"),
        (lambda d: d["theory"][0].update(body_uk="snake_case"), "Markdown"),
    ],
)
def test_load_rejects_malformed_content(tmp_path, mutate, message):
    data = _unit_dict()
    mutate(data)
    with pytest.raises(ContentError, match=message):
        load_unit_file(_write(tmp_path, data))


def _matching_item(**overrides) -> dict:
    item = {
        "ref": "1.3",
        "type": "matching",
        "prompt": "Which goes with which?",
        "prompt_uk": "Що з чим?",
        "item_start": 2,
        "items": ["We need to leave soon.", "I need to eat something."],
        "items_uk": ["Нам треба йти.", "Мені треба поїсти."],
        "options": ["I'm getting hungry.", "It's getting late.", "They're lying."],
        "options_uk": ["Я зголоднів.", "Уже пізно.", "Вони брешуть."],
        "answers": ["b", "a"],
    }
    item.update(overrides)
    return item


def test_load_matching_exercise(tmp_path):
    data = _unit_dict()
    data["exercises"].append(_matching_item())
    exercise = load_unit_file(_write(tmp_path, data)).exercises[2]
    assert exercise.item_labels() == [2, 3]
    assert exercise.answers == ["b", "a"]
    assert exercise.options_uk[1] == "Уже пізно."


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"answers": ["b"]}, "one letter per item"),
        ({"answers": ["b", "z"]}, "option letters"),
        ({"items": []}, "items"),
        ({"items_uk": ["one"]}, "items_uk"),
        ({"options_uk": ["one"]}, "options_uk"),
        ({"item_start": 0}, "item_start"),
    ],
)
def test_load_rejects_malformed_matching(tmp_path, overrides, message):
    data = _unit_dict()
    data["exercises"].append(_matching_item(**overrides))
    with pytest.raises(ContentError, match=message):
        load_unit_file(_write(tmp_path, data))


def test_matching_survives_the_database_round_trip(db, tmp_path):
    repo = GrammarRepository(db)
    repo.seed_if_empty(CURATED_TOPICS)
    data = _unit_dict()
    data["exercises"].append(_matching_item())
    _write(tmp_path, data)
    sync_content(repo, tmp_path)
    exercise = repo.get_exercise(repo.get_current_topic().id, "1.3")
    assert (exercise.items, exercise.item_start, exercise.answers) == (_matching_item()["items"], 2, ["b", "a"])
    assert exercise.items_uk and exercise.options_uk


def test_progress_ignores_refs_dropped_by_a_newer_version(db, tmp_path):
    repo = GrammarRepository(db)
    repo.seed_if_empty(CURATED_TOPICS)
    _write(tmp_path, _unit_dict())
    sync_content(repo, tmp_path)
    topic = repo.get_current_topic()
    repo.record_attempt(topic.id, "multiple_choice", True, datetime(2026, 1, 1), exercise_ref="1.2")

    edited = _unit_dict(version=2)
    edited["exercises"][1] = _matching_item(ref="1.2b")
    _write(tmp_path, edited)
    sync_content(repo, tmp_path)
    assert repo.attempted_refs(topic.id) == set()
    assert repo.solved_refs(topic.id) == set()


def test_load_rejects_bad_file_name_and_bad_json(tmp_path):
    with pytest.raises(ContentError, match="file name"):
        load_unit_file(_write(tmp_path, _unit_dict(), name="unit_one.json"))
    (tmp_path / "unit_002.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ContentError, match="invalid JSON"):
        load_unit_file(tmp_path / "unit_002.json")


# ----------------------------------------------------------------------
# syncing into the database
# ----------------------------------------------------------------------


def test_sync_loads_content_once_per_version(db, tmp_path):
    repo = GrammarRepository(db)
    repo.seed_if_empty(CURATED_TOPICS)
    _write(tmp_path, _unit_dict())

    assert sync_content(repo, tmp_path) == [1]
    topic = repo.get_current_topic()
    assert topic.content_version == 1
    assert repo.has_content(topic.id)
    assert len(repo.get_theory(topic.id)) == 1
    assert repo.get_theory(topic.id)[0].body_uk == "am / is / are + -ing"
    assert repo.get_exercise(topic.id, "1.1").prompt_uk == "Вона ___ (sleep)."
    assert [e.ref for e in repo.get_exercises(topic.id)] == ["1.1", "1.2"]

    assert sync_content(repo, tmp_path) == []  # same version: nothing to do


def test_sync_reloads_on_version_bump_and_keeps_progress(db, tmp_path):
    repo = GrammarRepository(db)
    repo.seed_if_empty(CURATED_TOPICS)
    _write(tmp_path, _unit_dict())
    sync_content(repo, tmp_path)
    topic = repo.get_current_topic()
    repo.record_attempt(topic.id, "fill_blank", True, datetime(2026, 1, 1), exercise_ref="1.1")

    edited = _unit_dict(version=2)
    edited["exercises"][0]["answers"] = ["is sleeping", "sleeps"]
    edited["exercises"].append(
        {"ref": "1.3", "type": "transform", "prompt": "Negate: She is sleeping.", "answers": ["She is not sleeping."]}
    )
    _write(tmp_path, edited)

    assert sync_content(repo, tmp_path) == [1]
    assert repo.get_topic(topic.id).content_version == 2
    assert [e.ref for e in repo.get_exercises(topic.id)] == ["1.1", "1.2", "1.3"]
    assert repo.get_exercise(topic.id, "1.1").answers == ["is sleeping", "sleeps"]
    # progress survived the reload
    assert repo.attempted_refs(topic.id) == {"1.1"}
    assert repo.solved_refs(topic.id) == {"1.1"}


def test_sync_skips_unit_with_no_matching_topic(db, tmp_path):
    repo = GrammarRepository(db)
    repo.seed_if_empty(["only one topic"])
    _write(tmp_path, _unit_dict(unit=5, title="x"), name="unit_005.json")
    assert sync_content(repo, tmp_path) == []


def test_sync_with_missing_directory_is_a_noop(db, tmp_path):
    repo = GrammarRepository(db)
    assert sync_content(repo, tmp_path / "nope") == []


def test_pick_exercise_goes_in_file_order_and_ends_the_pass(db, tmp_path):
    repo = GrammarRepository(db)
    repo.seed_if_empty(CURATED_TOPICS)
    _write(tmp_path, _unit_dict())
    sync_content(repo, tmp_path)
    topic = repo.get_current_topic()

    assert repo.pick_exercise(topic.id).ref == "1.1"  # an unanswered one is offered again until answered
    assert repo.pick_exercise(topic.id).ref == "1.1"

    repo.record_attempt(topic.id, "fill_blank", False, datetime(2026, 1, 1), exercise_ref="1.1", given_answer="x")
    assert repo.pick_exercise(topic.id).ref == "1.2"  # answered wrong still counts as "gone through"
    assert not repo.can_complete(topic.id)

    repo.record_attempt(topic.id, "multiple_choice", True, datetime(2026, 1, 1), exercise_ref="1.2", given_answer="b")
    assert repo.can_complete(topic.id)
    assert repo.pick_exercise(topic.id) is None  # pass over: time for the summary
    assert repo.pick_exercise(999) is None


def test_latest_results_keep_the_last_answer_per_exercise(db, tmp_path):
    repo = GrammarRepository(db)
    repo.seed_if_empty(CURATED_TOPICS)
    _write(tmp_path, _unit_dict())
    sync_content(repo, tmp_path)
    topic = repo.get_current_topic()

    repo.record_attempt(topic.id, "multiple_choice", True, datetime(2026, 1, 1), exercise_ref="1.2", given_answer="b")
    repo.record_attempt(topic.id, "fill_blank", True, datetime(2026, 1, 1), exercise_ref="1.1", given_answer="ok")
    repo.record_attempt(topic.id, "fill_blank", False, datetime(2026, 1, 2), exercise_ref="1.1", given_answer=None)
    results = repo.latest_results(topic.id)
    assert [(r.exercise.ref, r.is_correct, r.given_answer) for r in results] == [
        ("1.1", False, None),
        ("1.2", True, "b"),
    ]


def test_repeat_pass_serves_its_queue_then_ends(db, tmp_path):
    repo = GrammarRepository(db)
    repo.seed_if_empty(CURATED_TOPICS)
    data = _unit_dict()
    data["exercises"].append(_matching_item())
    _write(tmp_path, data)
    sync_content(repo, tmp_path)
    topic = repo.get_current_topic()
    for ref in ("1.1", "1.2", "1.3"):
        repo.record_attempt(topic.id, "x", ref != "1.2", datetime(2026, 1, 1), exercise_ref=ref)
    assert repo.pick_exercise(topic.id) is None

    repo.start_repeat(topic.id, ["1.3", "1.1"])  # stored in file order
    assert repo.repeat_queue(topic.id) == ["1.1", "1.3"]
    assert repo.pick_exercise(topic.id).ref == "1.1"
    repo.record_attempt(topic.id, "x", False, datetime(2026, 1, 2), exercise_ref="1.1")
    assert repo.pick_exercise(topic.id).ref == "1.3"
    repo.record_attempt(topic.id, "x", True, datetime(2026, 1, 2), exercise_ref="1.3")
    assert repo.repeat_queue(topic.id) is None
    assert repo.pick_exercise(topic.id) is None


# ----------------------------------------------------------------------
# answer checking
# ----------------------------------------------------------------------


def _ex(exercise_type="fill_blank", prompt="The baby ___ (sleep).", answers=("is sleeping",), **kw):
    return GrammarExercise(ref="t", exercise_type=exercise_type, prompt=prompt, answers=list(answers), **kw)


@pytest.mark.parametrize(
    "answer",
    [
        "is sleeping",
        "  Is   Sleeping ",
        "IS SLEEPING.",
        "The baby is sleeping.",  # whole sentence with the blank filled in
        "the baby is sleeping",
    ],
)
def test_fill_blank_accepts_equivalent_forms(answer):
    assert grammar_exercises.check_curated_text(_ex(), answer).correct


@pytest.mark.parametrize("answer", ["are sleeping", "is sleep", "sleeping", "is sleepng", "", "   "])
def test_fill_blank_is_strict_not_fuzzy(answer):
    assert not grammar_exercises.check_curated_text(_ex(), answer).correct


@pytest.mark.parametrize(
    "given, expected",
    [
        ("I'm not working", "I am not working"),
        ("I’m not working", "I am not working"),  # curly apostrophe (phone keyboards)
        ("She isn't working.", "She is not working"),
        ("They aren't working", "They are not working"),
        ("It's raining", "It is raining"),
        ("What's he doing?", "What is he doing"),
        ("Are they shouting?", "are they shouting"),
    ],
)
def test_contractions_and_punctuation_are_folded(given, expected):
    exercise = _ex("transform", "x", answers=(expected,))
    assert grammar_exercises.check_curated_text(exercise, given).correct


def test_word_order_and_word_choice_still_matter():
    exercise = _ex("transform", "Make a question", answers=("Is your brother playing tennis?",))
    assert not grammar_exercises.check_curated_text(exercise, "Your brother is playing tennis?").correct
    assert not grammar_exercises.check_curated_text(exercise, "Are your brother playing tennis?").correct


def test_feedback_shows_given_answer_correct_answer_and_explanation():
    exercise = _ex(explanation="The baby = he/she.")
    feedback = grammar_exercises.check_curated_text(exercise, "are sleeping")
    assert not feedback.correct
    assert feedback.message.startswith("Incorrect.")
    assert "Your answer: are sleeping" in feedback.message
    assert "Correct answer: is sleeping" in feedback.message
    assert "The baby = he/she." in feedback.message

    ok = grammar_exercises.check_curated_text(exercise, "is sleeping")
    assert ok.correct and ok.message.startswith("Correct!") and "The baby = he/she." in ok.message


def test_multiple_choice_feedback_names_the_correct_option():
    exercise = GrammarExercise(
        ref="m",
        exercise_type="multiple_choice",
        prompt="p",
        answers=["is knocking"],
        options=["knocks", "is knocking"],
        correct_index=1,
    )
    wrong = grammar_exercises.check_curated_choice(exercise, 0)
    assert not wrong.correct
    assert "knocks" in wrong.message and "is knocking" in wrong.message


def _matching_exercise() -> GrammarExercise:
    return GrammarExercise(
        ref="1.2",
        exercise_type="matching",
        prompt="Which goes with which?",
        answers=["e", "g", "a"],
        options=[f"option {c}" for c in "abcdefgh"],
        items=["We need to leave soon.", "Nowhere to live.", "Need to eat."],
        item_start=2,
    )


@pytest.mark.parametrize(
    "answer",
    [
        "2e 3g 4a",
        "2-e, 3 g, 4) a",
        "2: E\n3: G\n4: A",
        "4a 2e 3g",  # any order
        "e g a",  # just the letters, in item order
        "ega",
        "2е 3г 4а",  # Cyrillic е/г/а typed without switching layout
    ],
)
def test_matching_accepts_the_usual_ways_of_writing_pairs(answer):
    assert grammar_exercises.check_matching(_matching_exercise(), answer).correct


def test_matching_reports_missing_pairs_without_grading():
    result = grammar_exercises.check_matching(_matching_exercise(), "2e 3g")
    assert not result.complete and result.missing == [4]
    assert not grammar_exercises.check_matching(_matching_exercise(), "hello").complete


def test_matching_feedback_marks_each_pair():
    result = grammar_exercises.check_matching(_matching_exercise(), "2e 3a 4g")
    assert result.complete and not result.correct
    assert "1 of 3 right" in result.message
    assert "3 → a ✗ correct: g" in result.message
    assert "3 Nowhere to live. → g option g" in result.message


# --- other languages (SPEC.md 5.1) ----------------------------------------


def _loaded_repo(db, tmp_path):
    from core.grammar import content as grammar_content

    repo = GrammarRepository(db)
    repo.seed_if_empty(CURATED_TOPICS)
    (tmp_path / "unit_001.json").write_text(json.dumps(_unit_dict(), ensure_ascii=False), encoding="utf-8")
    grammar_content.sync_content(repo, tmp_path)
    topic_id = next(t.id for t in repo.list_topics() if t.order_index == 1)
    return repo, topic_id


def _write_ru(tmp_path, data):
    folder = tmp_path / "tr" / "ru" / "grammar"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "unit_001.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return tmp_path / "tr"


def test_russian_user_gets_russian_grammar_translations(db, tmp_path):
    from core.grammar import translations

    repo, topic_id = _loaded_repo(db, tmp_path)
    root = _write_ru(
        tmp_path,
        {"unit": 1, "theory": [{"title": "Правило (ru)", "body": "am / is / are + -ing"}],
         "exercises": {"1.1": {"prompt": "Она ___ (sleep).", "explanation": "Present continuous (ru)."}}},
    )
    assert translations.sync_content(repo, root) == 2
    assert translations.sync_content(repo, root) == 0  # idempotent

    assert repo.get_theory(topic_id)[0].title_uk == "Правило"
    repo.lang = "ru"
    assert repo.get_theory(topic_id)[0].title_uk == "Правило (ru)"
    ex = repo.get_exercise(topic_id, "1.1")
    assert (ex.prompt_uk, ex.explanation_uk) == ("Она ___ (sleep).", "Present continuous (ru).")


def test_missing_russian_grammar_falls_back_to_ukrainian(db, tmp_path):
    repo, topic_id = _loaded_repo(db, tmp_path)
    repo.lang = "ru"
    assert repo.get_exercise(topic_id, "1.1").prompt_uk == "Вона ___ (sleep)."
    assert repo.get_exercise(topic_id, "1.2").prompt_uk is None  # nothing to translate stays nothing
