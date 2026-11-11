import json

import pytest

from core.common.ai.fake_provider import FakeProvider
from core.common.ai.provider import AIGenerationError
from core.common.storage.db import Database
from core.vocab import sentences
from core.vocab.repository import VocabRepository


@pytest.fixture
def repo(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    db.init_schema()
    with db.connect() as conn:
        conn.execute("INSERT INTO users (id, telegram_id) VALUES (1, 1)")
        conn.commit()
    return VocabRepository(db)


def _write(dir_, name, words):
    (dir_ / name).write_text(json.dumps({"words": words}, ensure_ascii=False), encoding="utf-8")


def _item(english, answer=None):
    answer = answer or english
    return {
        "english": english,
        "sentences": [{"en": f"Sentence {i} with ___.", "answer": answer, "uk": f"Речення {i}."} for i in (1, 2, 3)],
    }


def test_every_shipped_file_is_valid_and_words_are_unique():
    seen = set()
    for path in sorted(sentences.CONTENT_DIR.glob("*.json")):
        loaded = sentences.load_file(path)  # raises ContentError on any problem
        assert not (seen & loaded.keys()), f"{path.name} repeats words from another file"
        seen |= loaded.keys()


@pytest.mark.parametrize(
    "bad",
    [
        {"english": "go", "sentences": []},
        {"english": "go", "sentences": [{"en": "No blank.", "answer": "go", "uk": "х"}] * 3},
        {"english": "go", "sentences": [{"en": "Two ___ ___.", "answer": "go", "uk": "х"}] * 3},
        {"english": "go", "sentences": [{"en": "A ___.", "answer": "", "uk": "х"}] * 3},
        {"sentences": []},
    ],
)
def test_malformed_items_are_rejected(tmp_path, bad):
    _write(tmp_path, "a.json", [bad])
    with pytest.raises(sentences.ContentError):
        sentences.load_file(tmp_path / "a.json")


def test_sync_matches_words_case_insensitively_and_is_idempotent(repo, tmp_path):
    word = repo.add_word(1, "Response", "відповідь")
    _write(tmp_path, "a.json", [_item("response"), _item("not in the base")])

    assert sentences.sync_content(repo, 1, tmp_path) == 1
    assert sentences.sync_content(repo, 1, tmp_path) == 0
    stored = repo.get_sentences(word.id)
    assert [s.sentence for s in stored] == ["Sentence 1 with ___.", "Sentence 2 with ___.", "Sentence 3 with ___."]
    assert {s.source for s in stored} == {"prepared"}


def test_prepared_sentences_go_before_earlier_ai_ones(repo, tmp_path):
    word = repo.add_word(1, "go", "йти")
    repo.add_sentence(word.id, "AI ___.", "go", "ШІ.", "ai")
    _write(tmp_path, "a.json", [_item("go")])

    sentences.sync_content(repo, 1, tmp_path)

    assert [s.source for s in repo.get_sentences(word.id)] == ["prepared", "prepared", "prepared", "ai"]


def test_broken_file_is_skipped_not_fatal(repo, tmp_path):
    repo.add_word(1, "go", "йти")
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    _write(tmp_path, "ok.json", [_item("go")])

    assert sentences.sync_content(repo, 1, tmp_path) == 1


def test_next_sentence_walks_the_stored_ones_within_a_run_then_generates(repo, tmp_path):
    word = repo.add_word(1, "go", "йти")
    _write(tmp_path, "a.json", [_item("go")])
    sentences.sync_content(repo, 1, tmp_path)
    provider = FakeProvider()

    used = set()
    picked = []
    for _ in range(4):
        s = sentences.next_sentence(repo, provider, word, used)
        used.add(s.id)
        picked.append(s.sentence)

    assert picked[:3] == ["Sentence 1 with ___.", "Sentence 2 with ___.", "Sentence 3 with ___."]
    assert "[test mode]" in picked[3]
    assert len(repo.get_sentences(word.id)) == 4  # stored: paid for once


def test_a_new_run_does_not_start_with_the_sentence_shown_last_time(repo, tmp_path):
    # User report: every run of the mode showed the same first sentence,
    # which they already remembered for that word.
    word = repo.add_word(1, "go", "йти")
    _write(tmp_path, "a.json", [_item("go")])
    sentences.sync_content(repo, 1, tmp_path)
    provider = FakeProvider()

    firsts = [sentences.next_sentence(repo, provider, word).sentence for _ in range(3)]

    assert len(set(firsts)) == 3


def test_ai_is_asked_only_once_every_stored_sentence_was_shown_twice(repo, tmp_path):
    word = repo.add_word(1, "go", "йти")
    _write(tmp_path, "a.json", [_item("go")])
    sentences.sync_content(repo, 1, tmp_path)
    provider = FakeProvider()

    shown = [sentences.next_sentence(repo, provider, word).sentence for _ in range(6)]
    assert not any("[test mode]" in s for s in shown)  # 3 stored x 2 shows, no AI yet

    assert "[test mode]" in sentences.next_sentence(repo, provider, word).sentence


def test_shows_are_recorded(repo):
    word = repo.add_word(1, "go", "йти")
    s = repo.add_sentence(word.id, "We ___ home.", "went", "Ми пішли додому.", "prepared")
    sentences.next_sentence(repo, FakeProvider(), word)
    stored = repo.get_sentence(s.id)
    assert stored.times_shown == 1 and stored.last_shown_at is not None


def test_old_database_gets_the_sentence_show_columns(tmp_path):
    import sqlite3

    from core.common.storage.db import Database

    path = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE word_sentences (id INTEGER PRIMARY KEY, word_id INTEGER NOT NULL, "
        "order_index INTEGER NOT NULL, sentence TEXT NOT NULL, answer TEXT NOT NULL, "
        "translation TEXT NOT NULL, source TEXT NOT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP);"
        "INSERT INTO word_sentences (word_id, order_index, sentence, answer, translation, source) "
        "VALUES (1, 1, 'We ___ home.', 'went', 'x', 'prepared');"
    )
    conn.commit()
    conn.close()

    Database(path).init_schema()

    row = sqlite3.connect(path).execute("SELECT times_shown, last_shown_at FROM word_sentences").fetchone()
    assert row == (0, None)


class _RealishProvider(FakeProvider):
    is_fake = False


def test_real_ai_sentences_are_kept_fake_ones_are_dropped_on_sync(repo, tmp_path):
    word = repo.add_word(1, "go", "йти")
    first = sentences.next_sentence(repo, _RealishProvider(), word)
    sentences.next_sentence(repo, FakeProvider(), word, {first.id})
    assert [s.source for s in repo.get_sentences(word.id)] == ["ai", "fake"]

    sentences.sync_content(repo, 1, tmp_path)

    assert [s.source for s in repo.get_sentences(word.id)] == ["ai"]


class _FailingProvider(FakeProvider):
    def generate_fill_blank_sentence(self, word, translation, avoid=None):
        raise AIGenerationError("down")


class _ScriptedProvider(FakeProvider):
    """Returns the given sentences in turn and records each `avoid` list."""

    is_fake = False

    def __init__(self, replies):
        self.replies = list(replies)
        self.avoid_calls = []

    def generate_fill_blank_sentence(self, word, translation, avoid=None):
        from core.common.ai.provider import FillBlankSentence

        self.avoid_calls.append(list(avoid or []))
        return FillBlankSentence(sentence=self.replies.pop(0), answer=word, translation="x")


def test_new_ai_sentence_is_asked_to_differ_from_the_existing_ones(repo):
    word = repo.add_word(1, "go", "йти")
    s = repo.add_sentence(word.id, "We ___ home after school.", "went", "x", "prepared")
    provider = _ScriptedProvider(["Let's ___ to the mountains next summer."])

    new = sentences.next_sentence(repo, provider, word, {s.id})

    assert provider.avoid_calls == [["We ___ home after school."]]
    assert new.sentence == "Let's ___ to the mountains next summer."


def test_a_near_copy_of_an_existing_sentence_is_retried_once(repo):
    word = repo.add_word(1, "go", "йти")
    s = repo.add_sentence(word.id, "We ___ home after school.", "went", "x", "prepared")
    provider = _ScriptedProvider(["We ___ home after work.", "Let's ___ to the mountains next summer."])

    new = sentences.next_sentence(repo, provider, word, {s.id})

    assert len(provider.avoid_calls) == 2
    assert "We ___ home after work." in provider.avoid_calls[1]  # told not to repeat that one either
    assert new.sentence == "Let's ___ to the mountains next summer."


def test_when_both_tries_are_near_copies_the_less_similar_is_kept(repo):
    word = repo.add_word(1, "go", "йти")
    s = repo.add_sentence(word.id, "We ___ home after school.", "went", "x", "prepared")
    provider = _ScriptedProvider(["We ___ home after school!", "We ___ home after the long day."])

    new = sentences.next_sentence(repo, provider, word, {s.id})

    assert new.sentence == "We ___ home after the long day."


def test_ai_failure_falls_back_to_a_stored_sentence_or_none(repo, tmp_path):
    word = repo.add_word(1, "go", "йти")
    lonely = repo.add_word(1, "run", "бігти")
    _write(tmp_path, "a.json", [_item("go")])
    sentences.sync_content(repo, 1, tmp_path)

    all_ids = {s.id for s in repo.get_sentences(word.id)}
    first_id = min(all_ids)
    # this run used all 3 -> AI needed -> it fails -> least-shown stored one
    fallback = sentences.next_sentence(repo, _FailingProvider(), word, all_ids)
    assert fallback.sentence == "Sentence 1 with ___." and fallback.id == first_id
    assert sentences.next_sentence(repo, _FailingProvider(), lonely) is None


def test_check_answer_accepts_blank_form_and_base_word(repo):
    word = repo.add_word(1, "go", "йти")
    sentence = repo.add_sentence(word.id, "We ___ home.", "went", "Ми пішли додому.", "prepared")

    assert sentences.check_answer("went", word, sentence)
    assert sentences.check_answer(" Go ", word, sentence)
    assert not sentences.check_answer("ran", word, sentence)
