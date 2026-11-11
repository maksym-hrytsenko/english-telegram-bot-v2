"""scripts/translate_content.py without the network: validation of model
output and how results are written into content/translations/<lang>/."""

import json

import pytest

from scripts import translate_content as tc


@pytest.fixture
def content(tmp_path, monkeypatch):
    monkeypatch.setattr(tc, "CONTENT", tmp_path)
    return tmp_path


def test_validate_requires_same_structure_and_markup():
    assert tc.validate("Вона ___ тут.", "Она ___ здесь.") is None
    assert tc.validate("Вона ___ тут.", "Она здесь.") is not None  # blank lost
    assert tc.validate("*жирний* текст", "жирный текст") is not None  # markdown lost
    assert tc.validate({"a": "x", "b": ["1", "2"]}, {"a": "y", "b": ["1"]}) is not None
    assert tc.validate("🇺🇦 впевнений", "🇺🇦 уверенный") is not None
    assert tc.validate("рядок\nдругий", "строка\nвторая") is None


def test_parse_json_tolerates_a_fence():
    assert tc.parse_json('```json\n{"a": "b"}\n```') == {"a": "b"}


def test_words_and_sentences_results_are_written_and_bad_items_skipped(content):
    words = tc.Unit("words-0000", "words", {"house": "будинок", "cat": "кіт"})
    written, problems = tc.apply_result(words, {"house": "дом", "cat": ""}, "ru")
    assert written == 1 and problems
    assert json.loads((content / "translations/ru/words.json").read_text()) == {"house": "дом"}

    sentences = tc.Unit("sentences-0000", "sentences", {"s0": {"en": "My house is big.", "uk": "Мій будинок великий."}},
                        {"keys": {"s0": "My ___ is big."}})
    tc.apply_result(sentences, {"s0": {"en": "My house is big.", "uk": "Мой дом большой."}}, "ru")
    assert json.loads((content / "translations/ru/sentences.json").read_text()) == {"My ___ is big.": "Мой дом большой."}


def test_grammar_unit_is_assembled_from_its_pieces(content):
    meta = {"unit": 7, "file": "unit_007.json", "pieces": 2, "theory_count": 1}
    a = tc.Unit("grammar-007-0", "grammar", {"T:t0": {"title": "Правило", "body": "*am* + -ing"}}, meta)
    b = tc.Unit("grammar-007-1", "grammar", {"E:7.1": {"prompt": "Вона ___ (sleep)."}}, meta)

    tc.apply_result(a, {"T:t0": {"title": "Правило", "body": "*am* + -ing"}}, "ru")
    assert not (content / "translations/ru/grammar/unit_007.json").exists()  # waits for the 2nd piece
    tc.apply_result(b, {"E:7.1": {"prompt": "Она ___ (sleep)."}}, "ru")

    data = json.loads((content / "translations/ru/grammar/unit_007.json").read_text())
    assert data == {"unit": 7, "theory": [{"title": "Правило", "body": "*am* + -ing"}],
                    "exercises": {"7.1": {"prompt": "Она ___ (sleep)."}}}


def test_build_units_skips_what_is_already_translated(content, tmp_path):
    import sqlite3

    db = tmp_path / "w.db"
    conn = sqlite3.connect(db)
    conn.executescript("CREATE TABLE words (id INTEGER PRIMARY KEY, english TEXT, translation TEXT);"
                       "INSERT INTO words (english, translation) VALUES ('house','будинок'), ('cat','кіт');")
    conn.commit()
    conn.close()
    (content / "translations/ru").mkdir(parents=True)
    (content / "translations/ru/words.json").write_text('{"house": "дом"}', encoding="utf-8")

    units = tc.build_units("ru", {"words"}, db)

    assert [u.items for u in units] == [{"cat": "кіт"}]
    assert tc.estimate(units, "claude-haiku-4-5-20251001")["requests"] == 1


def test_haiku_4_5_requests_send_no_effort_but_newer_models_use_low_effort():
    unit = tc.Unit("words-0000", "words", {"cat": "кіт"})
    assert "output_config" not in tc.request_params(unit, "claude-haiku-4-5-20251001", "ru")
    assert tc.request_params(unit, "claude-haiku-5-5", "ru")["output_config"] == {"effort": "low"}
