import json

import pytest

from core.practice import content, tasks
from core.practice.modes import BUILD, CONTENT_MODE_KEYS, DICTATION, FIND_ERROR


def test_every_content_mode_has_a_valid_shipped_file():
    files = {p.stem: p for p in content.CONTENT_DIR.glob("*.json")}
    assert set(files) == set(CONTENT_MODE_KEYS)
    for mode, path in files.items():
        loaded_mode, items = content.load_file(path)
        assert loaded_mode == mode
        assert len(items) >= 20, f"{path.name} has only {len(items)} tasks"


def test_shipped_tasks_are_not_duplicated_within_a_file():
    for path in content.CONTENT_DIR.glob("*.json"):
        mode, items = content.load_file(path)
        lines = [content.summary(mode, payload).lower() for _, payload in items]
        assert len(lines) == len(set(lines)), path.name


def test_shipped_build_tasks_accept_their_own_sentence_and_alternatives():
    _, items = content.load_file(content.CONTENT_DIR / "build.json")
    for _, payload in items:
        for sentence in [payload["en"], *payload.get("alternatives", [])]:
            assert tasks.check_build(tasks.words(sentence), payload)


def test_shipped_find_error_corrections_replace_the_wrong_word():
    _, items = content.load_file(content.CONTENT_DIR / "find_error.json")
    for _, payload in items:
        fixed = tasks.corrected_sentence(payload)
        if payload["answer"] == tasks.REMOVE_WORD:
            assert len(tasks.words(fixed)) == len(tasks.error_words(payload)) - 1
        else:
            assert payload["answer"] in fixed


def _write(tmp_path, mode, task_list):
    path = tmp_path / f"{mode}.json"
    path.write_text(json.dumps({"mode": mode, "tasks": task_list}), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "mode, task, message",
    [
        (BUILD, {"id": "1", "uk": "x", "en": "I live here now.", "extra": ["live"]}, "must not be in the sentence"),
        (BUILD, {"id": "1", "uk": "x", "en": "I live here now.", "extra": ["am"], "alternatives": ["I here live today."]},
         "not among the buttons"),
        (DICTATION, {"id": "1", "en": "I have 2 cats at home.", "uk": "x"}, "no digits"),
        (FIND_ERROR, {"id": "1", "sentence": "She go to go home.", "error": "go", "options": ["goes", "went", "gone"],
                      "answer": "goes", "explanation": "x", "uk": "x"}, "exactly one word"),
        ("definition", {"id": "1", "definition": "a small dog", "options": ["dog", "cat", "cow", "hen"],
                        "answer": "dog", "uk": "x"}, "gives the answer away"),
        ("collocation", {"id": "1", "sentence": "Make a decision.", "options": ["a", "b", "c", "d"], "answer": "a",
                         "phrase": "x", "uk": "x"}, "exactly one ___"),
        ("dialogue", {"id": "1", "situation": "x", "lines": ["A: ___", "You: ___"], "options": ["a", "b", "c"],
                      "answer": "a", "explanation": "x"}, "only the last line"),
        ("blitz", {"id": "1", "q": "x", "options": ["a", "b", "c", "d"], "answer": "e"}, "one of"),
        ("blitz", {"id": "1", "q": "x", "options": ["a", "b", "c"], "answer": "a"}, "exactly 4"),
    ],
)
def test_malformed_tasks_are_rejected(tmp_path, mode, task, message):
    with pytest.raises(content.ContentError, match=message):
        content.load_file(_write(tmp_path, mode, [task]))


def test_file_name_mode_and_duplicate_ids_are_checked(tmp_path):
    good = {"id": "1", "q": "x", "options": ["a", "b", "c", "d"], "answer": "a"}
    with pytest.raises(content.ContentError, match="duplicate id"):
        content.load_file(_write(tmp_path, "blitz", [good, good]))
    wrong_mode = tmp_path / "blitz.json"
    wrong_mode.write_text(json.dumps({"mode": "build", "tasks": [good]}), encoding="utf-8")
    with pytest.raises(content.ContentError, match='"mode" must be "blitz"'):
        content.load_file(wrong_mode)


# --- task logic ------------------------------------------------------------


def test_build_tiles_hide_the_capital_of_the_first_word_except_i():
    payload = {"uk": "x", "en": "The film had started.", "extra": ["has"]}
    tiles = tasks.build_tiles(payload)
    assert sorted(tiles) == sorted(["the", "film", "had", "started", "has"])
    assert "I" in tasks.build_tiles({"uk": "x", "en": "I am here.", "extra": ["is"]})


def test_check_build_accepts_alternatives_and_ignores_case():
    payload = {
        "uk": "x",
        "en": "If I had time, I would go.",
        "extra": ["will"],
        "alternatives": ["I would go if I had time."],
    }
    assert tasks.check_build(["if", "I", "had", "time", "I", "would", "go"], payload)
    assert tasks.check_build(["I", "would", "go", "if", "I", "had", "time"], payload)
    assert not tasks.check_build(["if", "I", "had", "time", "I", "will", "go"], payload)


def test_dictation_ignores_case_punctuation_and_contractions_but_not_words():
    payload = {"en": "I'm not sure whether it's ready.", "uk": "x"}
    assert tasks.check_dictation("i am not sure, whether it is ready", payload)
    assert tasks.check_dictation("I’m not sure whether it’s ready!", payload)
    assert not tasks.check_dictation("I'm not sure weather it's ready.", payload)
    assert tasks.dictation_misses("I'm not sure weather it's ready.", payload) == ["whether"]
    assert not tasks.check_dictation("   ", payload)


def test_dictation_alternatives_are_accepted():
    payload = {"en": "She's been here since May.", "uk": "x", "alternatives": ["She has been here since May."]}
    assert tasks.check_dictation("she has been here since may", payload)


def test_corrected_sentence_can_remove_an_extra_word():
    payload = {"sentence": "They let us to use it.", "error": "to", "answer": tasks.REMOVE_WORD}
    assert tasks.corrected_sentence(payload) == "They let us use it."
    assert tasks.option_label(tasks.REMOVE_WORD) == "🗑 прибрати слово"


def test_corrected_sentence_replaces_whole_word_only():
    payload = {"sentence": "I have lived here since five years.", "error": "since", "answer": "for"}
    assert tasks.corrected_sentence(payload) == "I have lived here for five years."
    assert tasks.error_index(payload) == 4
