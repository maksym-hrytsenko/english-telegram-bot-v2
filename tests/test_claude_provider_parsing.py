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
