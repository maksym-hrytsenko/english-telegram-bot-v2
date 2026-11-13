"""Every piece of study content shipped in the repo has a Russian translation.

New content (words, example sentences, usage notes, grammar, practice tasks)
must arrive together with its Russian version (SPEC.md 5.1, CLAUDE.md) - this
test fails until `python -m scripts.translate_manual status` shows zeros.
"""

import json

import pytest

from scripts import translate_content as tc


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_every_base_word_has_a_russian_translation():
    words = _load(tc.CONTENT / "translations" / "ru" / "words.json")
    missing = [
        item["english"]
        for path in sorted((tc.CONTENT / "vocab_sentences").glob("*.json"))
        for item in _load(path)["words"]
        if not (words.get(item["english"]) or "").strip()
    ]
    assert not missing, f"{len(missing)} words without Russian: {missing[:10]}"


@pytest.mark.parametrize("part", ["notes", "sentences", "grammar", "practice"])
def test_every_content_item_has_a_russian_translation(part, tmp_path):
    # the database is only read for the "words" part, so an empty path is fine
    units = tc.build_units("ru", {part}, tmp_path / "unused.db")
    left = sum(len(u.items) for u in units)
    assert left == 0, f"{part}: {left} items without Russian, first unit {units[0].custom_id}"


def test_no_half_applied_grammar_units_are_left():
    partial = sorted(p.name for p in (tc.CONTENT / "translations" / "ru" / "grammar").glob(".*.partial"))
    assert not partial, f"unfinished grammar translations: {partial}"
