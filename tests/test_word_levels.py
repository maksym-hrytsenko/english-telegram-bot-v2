"""CEFR levels of words (core/vocab/levels.py): the shipped file, packs
limited to the levels a user chose, per-user choice, the level picker."""

import json
import sqlite3

import pytest

from core.common import current_user
from core.common.storage import users as user_store
from core.common.storage.db import Database
from core.vocab import levels
from core.vocab.repository import VocabRepository
from core.vocab import session as vocab_session
from core.vocab.session import build_daily_pack
from scripts import translate_content as tc
from tests.test_multi_user import FRIEND, OWNER, _callback, _message, _to, _user, two_users  # noqa: F401


def _base(repo, tmp_path, words: dict[str, str]):
    for english in words:
        repo.add_base_word(english, "x")
    path = tmp_path / "levels.json"
    path.write_text(json.dumps(words))
    levels.sync_content(repo, path)


# --- the shipped levels ---------------------------------------------------------


def test_every_base_word_has_a_level():
    data = levels.load()
    missing = [
        item["english"]
        for path in sorted((tc.CONTENT / "vocab_sentences").glob("*.json"))
        for item in json.loads(path.read_text(encoding="utf-8"))["words"]
        if " ".join(item["english"].lower().split()) not in data
    ]
    assert not missing, f"{len(missing)} words without a level: {missing[:10]}"


def test_shipped_levels_look_sane():
    data = levels.load()
    assert set(data.values()) == set(levels.LEVELS)  # every level has words
    samples = {"Well done": "A1", "because of": "A2", "despite": "B1", "get back at": "C1", "bewilder": "C2"}
    assert {w: data[w.lower()] for w in samples} == samples


# --- selection helpers ----------------------------------------------------------


def test_parse_and_serialize():
    assert levels.parse(None) == levels.LEVELS
    assert levels.parse("b1, A2,zz") == ("A2", "B1")
    assert levels.serialize(["B1", "A2"]) == "A2,B1"
    assert levels.serialize(levels.LEVELS) is None
    assert levels.serialize([]) is None


def test_toggle_keeps_order_and_never_empties():
    assert levels.toggle(("A1", "B1"), "A2") == ("A1", "A2", "B1")
    assert levels.toggle(("A1", "B1"), "A1") == ("B1",)
    assert levels.toggle(("B1",), "B1") == ("B1",)
    assert levels.toggle(("B1",), "Z9") == ("B1",)


# --- packs ------------------------------------------------------------------------


def test_pack_takes_only_the_chosen_levels(db, tmp_path):
    repo = VocabRepository(db)
    _base(repo, tmp_path, {"cat": "A1", "dog": "A1", "despite": "B1", "hence": "C1", "bewilder": "C2"})
    user_store.set_word_levels(db, 1, "B1,C1")

    new_words, _ = build_daily_pack(repo, 1)

    assert {w.english for w in new_words} == {"despite", "hence"}


def test_no_choice_means_every_level(db, tmp_path):
    repo = VocabRepository(db)
    _base(repo, tmp_path, {"cat": "A1", "hence": "C1"})
    new_words, _ = build_daily_pack(repo, 1)
    assert {w.english for w in new_words} == {"cat", "hence"}


def test_hand_added_words_and_words_without_a_level_always_come(db, tmp_path):
    repo = VocabRepository(db)
    _base(repo, tmp_path, {"cat": "A1", "hence": "C1"})
    repo.add_base_word("unlevelled", "x")
    repo.add_word(1, "serendipity", "щаслива випадковість")
    user_store.set_word_levels(db, 1, "C1")

    new_words, _ = build_daily_pack(repo, 1)

    assert {w.english for w in new_words} == {"serendipity", "unlevelled", "hence"}


def test_levels_are_per_user(db, tmp_path):
    repo = VocabRepository(db)
    _base(repo, tmp_path, {"cat": "A1", "hence": "C1"})
    friend = user_store.get_or_create_user(db, 4242)
    user_store.set_word_levels(db, friend.id, "C1")

    assert {w.english for w in build_daily_pack(repo, friend.id)[0]} == {"hence"}
    assert {w.english for w in build_daily_pack(repo, 1)[0]} == {"cat", "hence"}


def test_counts_by_level_show_the_users_progress(db, tmp_path):
    repo = VocabRepository(db)
    _base(repo, tmp_path, {"cat": "A1", "dog": "A1", "hence": "C1"})
    repo.set_learned(repo.find_word(1, "cat").id, True, user_id=1)
    assert repo.count_base_words_by_level(1) == {"A1": (2, 1), "C1": (1, 0)}


def test_sync_is_idempotent_and_survives_a_broken_file(db, tmp_path):
    repo = VocabRepository(db)
    repo.add_base_word("Cat", "x")
    path = tmp_path / "levels.json"
    path.write_text(json.dumps({"cat": "a1", "dog": "Z9"}))
    assert levels.sync_content(repo, path) == 1
    assert levels.sync_content(repo, path) == 0
    path.write_text("{broken")
    assert levels.sync_content(repo, path) == 0


def test_old_database_gets_the_level_columns(tmp_path):
    path = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, telegram_id INTEGER UNIQUE NOT NULL, "
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, language TEXT);"
        "INSERT INTO users (telegram_id, language) VALUES (5, 'uk');"
        "CREATE TABLE words (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, english TEXT NOT NULL, "
        "translation TEXT NOT NULL, example TEXT, status TEXT NOT NULL DEFAULT 'new', "
        "interval INTEGER NOT NULL DEFAULT 0, ease_factor REAL NOT NULL DEFAULT 2.5, "
        "repetitions INTEGER NOT NULL DEFAULT 0, due_date DATE, last_reviewed_at DATETIME, "
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, learned_at DATETIME);"
        "INSERT INTO words (user_id, english, translation) VALUES (1, 'old', 'старе');"
    )
    conn.commit()
    conn.close()

    Database(path).init_schema()

    conn = sqlite3.connect(path)
    assert "level" in {r[1] for r in conn.execute("PRAGMA table_info(words)")}
    assert "word_levels" in {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    assert conn.execute("SELECT word_levels FROM users").fetchone()[0] is None  # = every level
    assert user_store.find_user(Database(path), 5).word_levels is None


# --- the level picker in the bot ------------------------------------------------------


def _markup_buttons(message):
    markup = message["kwargs"]["reply_markup"]
    return [button.text for row in markup.keyboard for button in row]


def test_new_user_picks_levels_right_after_the_language(two_users):
    bot, ctx, sent, edits = two_users
    bot.process_new_updates([_message(FRIEND, "/start"), _callback(FRIEND, "lang:ru")])
    picker = _to(sent, FRIEND)[-1]
    assert "Уровни слов" in picker["text"]
    assert "⬜" not in "".join(_markup_buttons(picker))  # everything on by default
    assert any(b.endswith("B1 · Средний") for b in _markup_buttons(picker))

    bot.process_new_updates([_callback(FRIEND, "lvl:t:A1:o"), _callback(FRIEND, "lvl:t:C2:o")])
    assert _user(ctx, FRIEND).word_levels == "A2,B1,B2,C1"
    assert any(b.startswith("⬜ A1") for b in _markup_buttons(edits[-1]))

    sent.clear()
    bot.process_new_updates([_callback(FRIEND, "lvl:done:o")])
    assert "A2, B1, B2, C1" in edits[-1]["text"]
    assert "Что умеет бот" in _to(sent, FRIEND)[-1]["text"]  # onboarding ends with the main menu
    assert _user(ctx, OWNER).word_levels is None


def test_levels_from_settings_and_the_last_level_stays_on(two_users):
    bot, ctx, sent, edits = two_users
    bot.process_new_updates([_message(OWNER, "🎚 Рівні слів")])
    assert "Рівні слів" in _to(sent, OWNER)[-1]["text"]

    for level in ("A1", "A2", "B1", "B2", "C1"):
        bot.process_new_updates([_callback(OWNER, f"lvl:t:{level}")])
    assert _user(ctx, OWNER).word_levels == "C2"
    bot.process_new_updates([_callback(OWNER, "lvl:t:C2")])
    assert _user(ctx, OWNER).word_levels == "C2"

    bot.process_new_updates([_callback(OWNER, "lvl:all"), _callback(OWNER, "lvl:done")])
    assert _user(ctx, OWNER).word_levels is None
    assert "усі" in edits[-1]["text"]


def test_levels_command_and_pack_follow_the_choice(two_users):
    bot, ctx, sent, edits = two_users
    with ctx.db.connect() as conn:  # word00..word14 -> A1, the rest -> C1
        for i in range(30):
            conn.execute("UPDATE words SET level = ? WHERE english = ?", ("A1" if i < 15 else "C1", f"word{i:02d}"))
        conn.commit()
    bot.process_new_updates([_message(OWNER, "/levels")])
    assert "Рівні слів" in _to(sent, OWNER)[-1]["text"]
    bot.process_new_updates([_callback(OWNER, "lvl:t:A1"), _callback(OWNER, "lvl:done")])

    with current_user.acting_as(ctx.owner):
        new_words, _ = build_daily_pack(ctx.vocab_repo, ctx.owner.id)
    assert new_words and all(int(w.english[4:]) >= 15 for w in new_words)


def _level_split(ctx):
    with ctx.db.connect() as conn:  # word00..word14 -> A1, the rest -> C1
        for i in range(30):
            conn.execute("UPDATE words SET level = ? WHERE english = ?", ("A1" if i < 15 else "C1", f"word{i:02d}"))
        conn.commit()


def test_by_default_new_words_come_from_every_level_mixed(db, tmp_path):
    repo = VocabRepository(db)
    _base(repo, tmp_path, {"despite": "B1", "hence": "C1", "because of": "A2"})
    path = tmp_path / "freq.json"
    path.write_text(json.dumps({"hence": 5.0, "despite": 4.0, "because of": 3.0}))
    from core.vocab import frequency
    frequency.sync_content(repo, path)

    new_words, _ = build_daily_pack(repo, 1)

    assert [w.english for w in new_words] == ["hence", "despite", "because of"]  # by frequency, not by level


def test_changing_levels_from_the_words_menu_refits_the_current_pack(two_users):
    bot, ctx, sent, edits = two_users
    _level_split(ctx)
    bot.process_new_updates([_message(OWNER, "/today")])
    pack = ctx.vocab_repo.get_active_pack(ctx.owner.id)
    assert any(int(w[4:]) < 15 for w in (x.english for x in ctx.vocab_repo.get_words_by_ids(pack.word_ids)))

    bot.process_new_updates([_message(OWNER, "🎚 Обрати рівні")])
    assert "Рівні слів" in _to(sent, OWNER)[-1]["text"]
    sent.clear()
    bot.process_new_updates([_callback(OWNER, "lvl:t:A1:w"), _callback(OWNER, "lvl:done:w")])

    refitted = ctx.vocab_repo.get_active_pack(ctx.owner.id)
    assert refitted.id == pack.id  # the same pack, its words swapped
    words = ctx.vocab_repo.get_words_by_ids(refitted.word_ids, ctx.owner.id)
    assert len([w for w in words if not w.is_learned]) == 10
    assert all(int(w.english[4:]) >= 15 for w in words)
    assert "замінено слів" in edits[-1]["text"]
    assert "Обери режим вивчення" in _to(sent, OWNER)[-1]["text"]  # back in the words menu


def test_refit_keeps_learned_words_and_fitting_new_ones(two_users):
    bot, ctx, sent, edits = two_users
    _level_split(ctx)
    repo = ctx.vocab_repo
    owner = ctx.owner.id
    learned = repo.find_word(owner, "word00")
    repo.set_learned(learned.id, True, user_id=owner)
    fitting = repo.find_word(owner, "word20")
    stale = repo.find_word(owner, "word01")
    pack = repo.create_pack(owner, [fitting.id, stale.id, learned.id])
    user_store.set_word_levels(ctx.db, owner, "C1")

    replaced = vocab_session.refit_pack_to_levels(repo, owner)

    ids = repo.get_active_pack(owner).word_ids
    assert replaced == 1
    assert fitting.id in ids and learned.id in ids and stale.id not in ids
    assert len(ids) == 11  # 10 new (all C1) + the learned one
    assert vocab_session.refit_pack_to_levels(repo, owner) == 0  # nothing left to swap


def test_words_menu_has_the_levels_button():
    from interfaces.telegram import menu
    assert menu.navigation_action("🎚 Обрати рівні") == menu.WORDS_LEVELS_ACTION
    assert menu.navigation_action("🎚 Рівні слів") == "levels"
    assert menu.WORDS_LEVELS_LABEL in menu._MENUS[menu.WORDS_MENU].labels
