import json

import pytest

from core.writing import analysis
from core.writing.models import review_from_dict
from core.writing.repository import WritingRepository, load_topics


@pytest.mark.parametrize(
    "entry,text",
    [
        ("study", "She studies every evening."),
        ("stop", "He stopped the car."),
        ("make", "We are making progress."),
        ("break (broke, broken)", "I broke my phone."),
        ("look up", "Look it up in the dictionary."),
        ("get rid of sth", "I finally got rid of the old sofa."),  # irregular "got" is in no list...
    ],
)
def test_is_used_finds_forms(entry, text):
    if entry == "get rid of sth":
        # ...so it isn't found locally - the AI's "used" covers irregular forms
        assert not analysis.is_used(entry, text)
        assert analysis.is_used(entry, "Get rid of it.")
    else:
        assert analysis.is_used(entry, text)


def test_is_used_does_not_match_unrelated_words():
    assert not analysis.is_used("cat", "I like dogs and catalogues.")
    assert not analysis.is_used("look up", "Look at the sky. It is up there somewhere far away.")


def test_count_words():
    assert analysis.count_words("I don't know, it's fine. 123") == 5


def test_review_from_dict_clamps_scores_and_keeps_every_target_word():
    data = {
        "scores": {"task": 7, "grammar": "3", "vocabulary": None, "coherence": 4.4},
        "level": "B1",
        "summary": "Добре.",
        "errors": [{"fragment": "he go", "correction": "he goes", "explanation": "-s"}, {"fragment": ""}, "junk"],
        "word_usage": [{"word": "Apple", "used": True, "correct": False, "comment": "не те значення"}],
        "corrected_text": "Fixed.",
    }
    review = review_from_dict(data, ["apple", "pear"])
    assert review.scores == {"task": 5, "grammar": 3, "vocabulary": 0, "coherence": 4}
    assert review.total == 12 and review.max_total == 20
    assert len(review.errors) == 1
    assert [(u.word, u.used, u.correct) for u in review.word_usage] == [("apple", True, False), ("pear", False, False)]


def test_review_from_dict_rejects_garbage():
    assert review_from_dict({"summary": "x"}, []) is None
    assert review_from_dict([], []) is None


def test_shipped_topics_are_valid():
    topics = load_topics()
    assert len(topics) >= 90
    assert len({t["en"] for t in topics}) == len(topics)
    assert all(t["en"] and t["uk"] and t["ru"] for t in topics)


def test_pick_topic_prefers_unwritten_ones(db):
    repo = WritingRepository(db)
    topics = [{"id": 1, "en": "A", "uk": "А"}, {"id": 2, "en": "B", "uk": "Б"}]
    repo.save(1, "topic", "A", [], "text", 1, None)
    assert all(repo.pick_topic(1, topics)["en"] == "B" for _ in range(10))


def test_claude_review_writing_parses_and_sends_the_task(monkeypatch):
    from core.common.ai.claude_provider import ClaudeProvider
    from core.writing.models import WritingTask

    provider = ClaudeProvider(api_key="test-key-never-used", model="test-model")
    seen = {}

    def fake(system, user, max_tokens=1024, temperature=None):
        seen["user"] = user
        return {"scores": {"task": 4, "grammar": 4, "vocabulary": 4, "coherence": 4}, "level": "B1"}

    monkeypatch.setattr(provider, "_complete_json", fake)
    task = WritingTask("topic", "Describe X.", "Опиши X.", ["apple"], 80, 150)

    review = provider.review_writing("My text.", task)

    assert review.total == 16
    assert "Describe X." in seen["user"] and "apple" in seen["user"] and "My text." in seen["user"]
