"""Parsing of Claude's JSON for the add-word mode. `_complete_json` is
stubbed, so nothing here touches the network or the real API key."""

import pytest

from core.common.ai.claude_provider import ClaudeProvider
from core.common.ai.provider import WORD_OK, WORD_TYPO, WORD_UNKNOWN, AIGenerationError


def _provider(monkeypatch, data) -> ClaudeProvider:
    provider = ClaudeProvider(api_key="test-key-never-used", model="test-model")
    monkeypatch.setattr(provider, "_complete_json", lambda *args, **kwargs: data)
    return provider


def test_check_word_ok(monkeypatch):
    check = _provider(monkeypatch, {"status": "ok", "word": "apple", "translation": "яблуко"}).check_word("Apple")
    assert (check.status, check.word, check.translation) == (WORD_OK, "apple", "яблуко")


def test_check_word_typo_keeps_up_to_4_suggestions(monkeypatch):
    data = {
        "status": "typo",
        "suggestions": [{"word": f"w{i}", "translation": f"п{i}"} for i in range(6)] + [{"word": ""}],
    }
    check = _provider(monkeypatch, data).check_word("wx")
    assert check.status == WORD_TYPO
    assert [s.word for s in check.suggestions] == ["w0", "w1", "w2", "w3"]


def test_check_word_typo_without_suggestions_is_unknown(monkeypatch):
    assert _provider(monkeypatch, {"status": "typo", "suggestions": []}).check_word("qq").status == WORD_UNKNOWN


@pytest.mark.parametrize("data", [{"status": "ok", "word": "apple"}, {"status": "maybe"}, {}])
def test_check_word_unusable_answer_raises(monkeypatch, data):
    with pytest.raises(AIGenerationError):
        _provider(monkeypatch, data).check_word("apple")


def test_generate_fill_blank_sentences_drops_unusable_items(monkeypatch):
    good = {"sentence": "I ate an ___.", "answer": "apple", "translation": "Я з'їв яблуко."}
    data = {"sentences": [good, {"sentence": "No blank.", "answer": "apple", "translation": "x"}, {"answer": "x"}, good]}
    result = _provider(monkeypatch, data).generate_fill_blank_sentences("apple", "яблуко", 3)
    assert len(result) == 2 and result[0].answer == "apple"


def test_generate_fill_blank_sentences_raises_when_none_usable(monkeypatch):
    with pytest.raises(AIGenerationError):
        _provider(monkeypatch, {"sentences": []}).generate_fill_blank_sentences("apple", "яблуко", 3)


def test_generate_fill_blank_sentence_sends_existing_sentences_and_high_temperature(monkeypatch):
    provider = ClaudeProvider(api_key="test-key-never-used", model="test-model")
    calls = []

    def fake_complete_json(system, user, max_tokens=1024, temperature=None):
        calls.append({"system": system, "user": user, "temperature": temperature})
        return {"sentence": "Let's ___ out.", "answer": "go", "translation": "Ходімо."}

    monkeypatch.setattr(provider, "_complete_json", fake_complete_json)

    provider.generate_fill_blank_sentence("go", "йти", avoid=["We ___ home."])

    assert "We ___ home." in calls[0]["user"]
    assert "НЕ повторюй" in calls[0]["user"]
    assert calls[0]["temperature"] == 1.0


# --- other languages (SPEC.md 5.1) ----------------------------------------


def test_check_word_keeps_translations_into_other_languages(monkeypatch):
    data = {"status": "ok", "word": "apple", "translation": "яблуко", "translations": {"ru": "яблоко", "xx": "?"}}
    check = _provider(monkeypatch, data).check_word("apple")
    assert check.translations == {"ru": "яблоко"}


def test_fill_blank_sentences_keep_translations(monkeypatch):
    item = {"sentence": "I ate an ___.", "answer": "apple", "translation": "Я з'їв яблуко.",
            "translations": {"ru": "Я съел яблоко."}}
    material = _provider(monkeypatch, {"sentences": [item], "usage_note": "x note",
                                       "usage_note_translations": {"ru": "x заметка"}}).generate_word_material("apple", "яблуко", 1)
    assert material.sentences[0].translations == {"ru": "Я съел яблоко."}
    assert material.usage_note_translations == {"ru": "x заметка"}


def test_translate_all_needs_ukrainian(monkeypatch):
    assert _provider(monkeypatch, {"uk": "яблуко", "ru": "яблоко"}).translate_all("apple") == {"uk": "яблуко", "ru": "яблоко"}
    with pytest.raises(AIGenerationError):
        _provider(monkeypatch, {"ru": "яблоко"}).translate_all("apple")


def test_feedback_prompts_ask_for_the_learners_language(monkeypatch):
    from core.writing.models import WritingTask

    provider = ClaudeProvider(api_key="test-key-never-used", model="test-model")
    systems = []

    def fake(system, user, max_tokens=1024, temperature=None):
        systems.append(system)
        return {"correct": True, "message": "ok", "scores": {"task": 1, "grammar": 1, "vocabulary": 1, "coherence": 1}}

    monkeypatch.setattr(provider, "_complete_json", fake)
    provider.check_sentence("I go.", ["go"], "ru")
    provider.review_writing("Text.", WritingTask("topic", "T", "T", [], 80, 150), "ru")
    provider.check_sentence("I go.", ["go"])
    assert all("російською, а не українською" in s for s in systems[:2])
    assert "російською, а не українською" not in systems[2]
