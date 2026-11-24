"""Lexi Reader link (SPEC.md 5.4): keys, adding words from books, the HTTP endpoint."""

import json
import urllib.error
import urllib.request

import pytest

from core.common.storage.users import get_or_create_user
from core.reader.repository import ReaderRepository
from core.reader.service import STATUS_ADDED, STATUS_EXISTS, InvalidWord, ReaderWord, add_from_reader
from core.vocab.repository import VocabRepository
from interfaces.http import reader_api


def word(**overrides) -> ReaderWord:
    data = {"english": "lighthouse", "translations": {"uk": "маяк", "ru": "маяк"},
            "sentence": "Old Petro lived in a lighthouse.", "sentence_translations": {"uk": "Старий Петро жив на маяку."},
            "book": "The Lighthouse Keeper", "level": "B1"}
    data.update(overrides)
    return ReaderWord.from_json(data)


def test_a_new_key_replaces_the_old_one_and_can_be_revoked(db):
    repo = ReaderRepository(db)
    first = repo.issue_token(1)
    second = repo.issue_token(1)
    assert repo.user_id_for(first) is None
    assert repo.user_id_for(second) == 1
    assert repo.revoke(1)
    assert repo.user_id_for(second) is None
    assert not repo.revoke(1)


def test_only_the_hash_of_the_key_is_stored(db):
    token = ReaderRepository(db).issue_token(1)
    with db.connect() as conn:
        stored = conn.execute("SELECT token_hash FROM reader_tokens").fetchone()["token_hash"]
    assert token not in stored and len(stored) == 64


def test_new_word_is_added_with_the_book_sentence_and_both_translations(db):
    vocab, reader = VocabRepository(db), ReaderRepository(db)
    result = add_from_reader(vocab, reader, 1, word())
    assert result.status == STATUS_ADDED
    added = vocab.find_word(1, "lighthouse")
    assert added.translation == "маяк" and added.example == "Old Petro lived in a lighthouse."
    with db.connect() as conn:
        ru = conn.execute("SELECT translation FROM word_translations WHERE word_id = ? AND lang = 'ru'", (added.id,)).fetchone()
    assert ru["translation"] == "маяк"
    encounters = reader.encounters(1, added.id)
    assert [(e.book, e.sentence_translation) for e in encounters] == [("The Lighthouse Keeper", "Старий Петро жив на маяку.")]


def test_existing_word_is_not_duplicated_only_the_encounter_is_recorded(db):
    vocab, reader = VocabRepository(db), ReaderRepository(db)
    original = vocab.add_word(1, "Lighthouse", "маяк (свій переклад)")
    result = add_from_reader(vocab, reader, 1, word(english="lighthouse", translations={"uk": "інший"}))
    assert result.status == STATUS_EXISTS
    assert result.translation == "маяк (свій переклад)"
    assert vocab.count_words(1) == 1
    assert vocab.find_word(1, "lighthouse").translation == "маяк (свій переклад)"
    assert len(reader.encounters(1, original.id)) == 1
    add_from_reader(vocab, reader, 1, word(book="Another book"))
    assert [e.book for e in reader.encounters(1, original.id)] == ["The Lighthouse Keeper", "Another book"]


def test_word_from_the_shared_dictionary_is_given_to_another_user_as_it_is(db):
    vocab, reader = VocabRepository(db), ReaderRepository(db)
    vocab.add_word(1, "storm", "шторм")
    other = get_or_create_user(db, telegram_id=555)
    result = add_from_reader(vocab, reader, other.id, word(english="storm", translations={"uk": "буря"}))
    assert result.status == STATUS_ADDED
    assert vocab.find_word(other.id, "storm").translation == "шторм"
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM words WHERE english = 'storm'").fetchone()["c"] == 1


def test_russian_only_translation_is_still_accepted(db):
    result = add_from_reader(VocabRepository(db), ReaderRepository(db), 1,
                             word(english="wave", translations={"ru": "волна"}), lang="ru")
    assert result.status == STATUS_ADDED and result.translation == "волна"


@pytest.mark.parametrize("data", [{}, {"english": ""}, {"english": "x" * 81, "translations": {"uk": "a"}},
                                  {"english": "word", "translations": {"en": "word"}}, []])
def test_invalid_words_are_rejected(data):
    with pytest.raises(InvalidWord):
        ReaderWord.from_json(data)


OWNER_TELEGRAM_ID = 1  # the singleton user of the db fixture
OTHER_TELEGRAM_ID = 555


@pytest.fixture
def api(db):
    server = reader_api.start(db, "127.0.0.1", 0, allowed_telegram_ids=lambda: frozenset({OWNER_TELEGRAM_ID}))
    yield f"http://127.0.0.1:{server.server_address[1]}", ReaderRepository(db).issue_token(1)
    server.shutdown()


def call(url, token=None, body=None, telegram_id=OWNER_TELEGRAM_ID):
    request = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    if telegram_id is not None:
        request.add_header("X-Telegram-User-Id", str(telegram_id))
    request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_http_ping_and_add(api, db):
    base, token = api
    status, body = call(f"{base}/reader/ping", token)
    assert status == 200 and body["telegram_id"] == OWNER_TELEGRAM_ID
    assert call(f"{base}/reader/ping", "wrong")[0] == 401
    status, body = call(f"{base}/reader/words", token, {"english": "boat", "translations": {"uk": "човен", "ru": "лодка"},
                                                         "sentence": "Petro saw a small boat.", "book": "Lighthouse"})
    assert status == 200 and body["status"] == "added" and body["english"] == "boat"
    status, body = call(f"{base}/reader/words", token, {"english": "Boat", "translations": {"uk": "човен"}})
    assert body["status"] == "exists"
    assert call(f"{base}/reader/words", token, {"english": ""})[0] == 400
    assert call(f"{base}/reader/words", None, {"english": "x", "translations": {"uk": "x"}})[0] == 401
    assert call(f"{base}/nope", token)[0] == 404


def test_a_key_works_only_with_its_owners_telegram_id(api):
    base, token = api
    assert call(f"{base}/reader/ping", token, telegram_id=None)[0] == 403
    assert call(f"{base}/reader/ping", token, telegram_id=OTHER_TELEGRAM_ID)[0] == 403
    body = {"english": "anchor", "translations": {"uk": "якір"}}
    assert call(f"{base}/reader/words", token, body, telegram_id=OTHER_TELEGRAM_ID)[0] == 403


def test_users_outside_the_reader_allow_list_are_refused(api, db):
    base, _ = api
    other = get_or_create_user(db, telegram_id=OTHER_TELEGRAM_ID)
    other_token = ReaderRepository(db).issue_token(other.id)
    status, _ = call(f"{base}/reader/words", other_token, {"english": "anchor", "translations": {"uk": "якір"}},
                     telegram_id=OTHER_TELEGRAM_ID)
    assert status == 403
    assert VocabRepository(db).find_word(other.id, "anchor") is None


def test_a_word_from_the_reader_reaches_only_its_sender(api, db):
    base, token = api
    vocab = VocabRepository(db)
    other = get_or_create_user(db, telegram_id=OTHER_TELEGRAM_ID)
    vocab.add_word(other.id, "harbour", "гавань")
    before = vocab.count_words(other.id)
    status, body = call(f"{base}/reader/words", token, {
        "english": "seagull", "translations": {"uk": "чайка"}, "sentence": "A seagull cried over the harbour.",
        "book": "The Lighthouse Keeper"})
    assert status == 200 and body["status"] == STATUS_ADDED
    owner_word = vocab.find_word(1, "seagull")
    assert owner_word is not None and owner_word.example == "A seagull cried over the harbour."
    assert vocab.find_word(other.id, "seagull") is None
    assert vocab.count_words(other.id) == before
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM word_encounters WHERE user_id = ?", (other.id,)).fetchone()["c"] == 0


def test_a_retried_word_is_recorded_once(db):
    vocab, reader = VocabRepository(db), ReaderRepository(db)
    first = add_from_reader(vocab, reader, 1, word())
    again = add_from_reader(vocab, reader, 1, word())
    assert (first.status, again.status) == (STATUS_ADDED, STATUS_EXISTS)
    assert len(reader.encounters(1, vocab.find_word(1, "lighthouse").id)) == 1


def test_an_existing_database_gets_the_reader_tables(tmp_path):
    from core.common.storage.db import Database

    path = tmp_path / "old.db"
    old = Database(str(path))
    old.init_schema()
    with old.connect() as conn:
        conn.execute("DROP TABLE reader_tokens")
        conn.execute("DROP TABLE word_encounters")
        conn.commit()
    Database(str(path)).init_schema()
    with old.connect() as conn:
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"reader_tokens", "word_encounters"} <= tables


# --- words the user asked for open the next packs ------------------------------

def _base(vocab, db, english, translation, level="A1", frequency=6.0):
    word = vocab.add_base_word(english, translation)
    with db.connect() as conn:
        conn.execute("UPDATE words SET level = ?, frequency = ? WHERE id = ?", (level, frequency, word.id))
        conn.commit()
    return word


def _requested_on(db, english, day):
    with db.connect() as conn:
        conn.execute("UPDATE user_words SET requested_at = ? WHERE word_id = (SELECT id FROM words WHERE english = ?)",
                     (f"{day} 10:00:00.000", english))
        conn.commit()


def test_words_from_the_reader_come_first_in_the_next_pack_later_days_first(db):
    vocab, reader = VocabRepository(db), ReaderRepository(db)
    for english in ("time", "people", "water"):
        _base(vocab, db, english, "x", frequency=7.0)
    _base(vocab, db, "grape", "виноград", frequency=3.0)
    _base(vocab, db, "vine", "лоза", frequency=2.5)
    assert {w.english for w in vocab.get_unlearned_words(1, 3)} == {"time", "people", "water"}
    add_from_reader(vocab, reader, 1, word(english="grape", translations={"uk": "виноград"}))
    add_from_reader(vocab, reader, 1, word(english="vine", translations={"uk": "лоза"}))
    first = [w.english for w in vocab.get_unlearned_words(1, 3)]
    assert first[:2] == ["grape", "vine"] and first[2] in {"time", "people", "water"}  # same day: usual order
    _requested_on(db, "grape", "2026-11-20")
    _requested_on(db, "vine", "2026-11-23")
    assert [w.english for w in vocab.get_unlearned_words(1, 2)] == ["vine", "grape"]  # the later day first
    # met again in a book today: back to the front
    add_from_reader(vocab, reader, 1, word(english="grape", translations={"uk": "виноград"}, sentence="Sour grapes."))
    assert [w.english for w in vocab.get_unlearned_words(1, 2)] == ["grape", "vine"]


def test_asked_for_words_pass_the_level_filter_and_dont_reach_other_users(db):
    vocab, reader = VocabRepository(db), ReaderRepository(db)
    _base(vocab, db, "house", "дім", level="A1")
    _base(vocab, db, "ubiquitous", "всюдисущий", level="C2", frequency=3.0)
    other = get_or_create_user(db, telegram_id=OTHER_TELEGRAM_ID)
    with db.connect() as conn:
        conn.execute("UPDATE users SET word_levels = 'A1'")
        conn.commit()
    assert [w.english for w in vocab.get_unlearned_words(1, 5)] == ["house"]
    add_from_reader(vocab, reader, 1, word(english="ubiquitous", translations={"uk": "всюдисущий"}))
    assert [w.english for w in vocab.get_unlearned_words(1, 5)] == ["ubiquitous", "house"]
    assert [w.english for w in vocab.get_unlearned_words(other.id, 5)] == ["house"]


def test_a_learned_word_met_again_stays_learned(db):
    vocab, reader = VocabRepository(db), ReaderRepository(db)
    added = vocab.add_word(1, "anchor", "якір")
    with db.connect() as conn:
        conn.execute("UPDATE user_words SET learned_at = CURRENT_TIMESTAMP, requested_at = NULL WHERE word_id = ?", (added.id,))
        conn.commit()
    add_from_reader(vocab, reader, 1, word(english="anchor", translations={"uk": "якір"}))
    with db.connect() as conn:
        row = conn.execute("SELECT learned_at, requested_at FROM user_words WHERE word_id = ?", (added.id,)).fetchone()
    assert row["learned_at"] is not None and row["requested_at"] is None


def test_hand_added_words_of_an_old_database_count_as_requested(tmp_path):
    from core.common.storage.db import Database
    from core.common.storage.users import get_or_create_singleton_user

    path = tmp_path / "old.db"
    old = Database(str(path))
    old.init_schema()
    get_or_create_singleton_user(old, telegram_id=1)
    vocab = VocabRepository(old)
    mine = vocab.add_word(1, "lantern", "ліхтар")
    base = vocab.add_base_word("river", "річка")
    with old.connect() as conn:
        conn.execute("INSERT OR IGNORE INTO user_words (user_id, word_id) VALUES (1, ?)", (base.id,))
        conn.execute("ALTER TABLE user_words DROP COLUMN requested_at")
        conn.commit()
    Database(str(path)).init_schema()
    with old.connect() as conn:
        rows = {r["word_id"]: r["requested_at"] for r in conn.execute("SELECT word_id, requested_at FROM user_words")}
    assert rows[mine.id] is not None and rows[base.id] is None
