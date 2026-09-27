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


def test_sentence_for_attempt_walks_the_stored_ones_then_generates(repo, tmp_path):
    word = repo.add_word(1, "go", "йти")
    _write(tmp_path, "a.json", [_item("go")])
    sentences.sync_content(repo, 1, tmp_path)
    provider = FakeProvider()

    picked = [sentences.sentence_for_attempt(repo, provider, word, n).sentence for n in range(4)]

    assert picked[:3] == ["Sentence 1 with ___.", "Sentence 2 with ___.", "Sentence 3 with ___."]
    assert "[test mode]" in picked[3]
    # stored: the next run reuses it instead of paying for it again
    assert sentences.sentence_for_attempt(repo, provider, word, 3).sentence == picked[3]
    assert len(repo.get_sentences(word.id)) == 4


class _RealishProvider(FakeProvider):
    is_fake = False


def test_real_ai_sentences_are_kept_fake_ones_are_dropped_on_sync(repo, tmp_path):
    word = repo.add_word(1, "go", "йти")
    sentences.sentence_for_attempt(repo, _RealishProvider(), word, 0)
    sentences.sentence_for_attempt(repo, FakeProvider(), word, 1)
    assert [s.source for s in repo.get_sentences(word.id)] == ["ai", "fake"]

    sentences.sync_content(repo, 1, tmp_path)

    assert [s.source for s in repo.get_sentences(word.id)] == ["ai"]


class _FailingProvider(FakeProvider):
    def generate_fill_blank_sentence(self, word, translation):
        raise AIGenerationError("down")


def test_ai_failure_falls_back_to_a_stored_sentence_or_none(repo, tmp_path):
    word = repo.add_word(1, "go", "йти")
    lonely = repo.add_word(1, "run", "бігти")
    _write(tmp_path, "a.json", [_item("go")])
    sentences.sync_content(repo, 1, tmp_path)

    assert sentences.sentence_for_attempt(repo, _FailingProvider(), word, 4).sentence == "Sentence 2 with ___."
    assert sentences.sentence_for_attempt(repo, _FailingProvider(), lonely, 0) is None


def test_check_answer_accepts_blank_form_and_base_word(repo):
    word = repo.add_word(1, "go", "йти")
    sentence = repo.add_sentence(word.id, "We ___ home.", "went", "Ми пішли додому.", "prepared")

    assert sentences.check_answer("went", word, sentence)
    assert sentences.check_answer(" Go ", word, sentence)
    assert not sentences.check_answer("ran", word, sentence)
