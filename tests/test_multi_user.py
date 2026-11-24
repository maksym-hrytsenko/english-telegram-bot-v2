"""Several users in one bot (SPEC.md 4.3): shared content, per-user progress,
language and settings; access requests; migration of a single-user database."""

import itertools
import sqlite3
import threading
import time
from datetime import datetime

import pytest
import telebot

import config
from core.common import current_user
from core.common.ai.fake_provider import FakeProvider
from core.common.models import User
from core.common.storage import users as user_store
from core.common.storage.db import Database
from core.grammar.repository import GrammarRepository
from core.notifications.repository import NotificationRepository
from core.notifications.scheduler import NotificationScheduler
from core.practice.repository import PracticeRepository
from core.terms.repository import TermsRepository
from core.vocab import session as vocab_session
from core.vocab.repository import VocabRepository
from interfaces.telegram import context as tg_context
from interfaces.telegram.bot import build_context, register_all_handlers

OWNER = 555555
FRIEND = 777777
STRANGER = 888888
_ids = itertools.count(50_000)


def _message(telegram_id: int, text: str):
    return telebot.types.Update.de_json({
        "update_id": next(_ids),
        "message": {"message_id": next(_ids), "date": 0, "chat": {"id": telegram_id, "type": "private"},
                    "from": {"id": telegram_id, "is_bot": False, "first_name": f"U{telegram_id}"}, "text": text},
    })


def _callback(telegram_id: int, data: str):
    return telebot.types.Update.de_json({
        "update_id": next(_ids),
        "callback_query": {
            "id": str(next(_ids)), "from": {"id": telegram_id, "is_bot": False, "first_name": f"U{telegram_id}"},
            "message": {"message_id": next(_ids), "date": 0, "chat": {"id": telegram_id, "type": "private"},
                        "from": {"id": 999, "is_bot": True, "first_name": "Bot"}, "text": "x"},
            "chat_instance": "1", "data": data,
        },
    })


def _fake_network(bot, sent, edits):
    def send_message(chat_id, text=None, **kwargs):
        sent.append({"chat_id": chat_id, "text": text, "kwargs": kwargs})
        return telebot.types.Message.de_json({
            "message_id": next(_ids), "date": 0, "chat": {"id": chat_id, "type": "private"},
            "from": {"id": 999, "is_bot": True, "first_name": "Bot"}, "text": text or "",
        })

    bot.send_message = send_message
    bot.edit_message_text = lambda text, **kw: edits.append({"text": text, "kwargs": kw})
    bot.answer_callback_query = lambda *a, **k: None
    bot.delete_message = lambda *a, **k: None
    bot.send_audio = lambda *a, **k: None
    bot.send_voice = lambda *a, **k: None


@pytest.fixture
def two_users(tmp_path, monkeypatch):
    """Owner (Ukrainian) + a friend allowed in .env; a small shared word base."""
    monkeypatch.setattr(config, "ALLOWED_TELEGRAM_USER_ID", OWNER)
    monkeypatch.setattr(config, "ALLOWED_TELEGRAM_USER_IDS", frozenset({FRIEND}))
    monkeypatch.setattr(config, "OPEN_ACCESS", False)
    monkeypatch.setattr(tg_context, "_last_request", {})
    bot = telebot.TeleBot("123456:TEST-TOKEN", parse_mode=None, threaded=False)
    sent, edits = [], []
    _fake_network(bot, sent, edits)
    ctx = build_context(bot, db_path=str(tmp_path / "multi.db"), provider=FakeProvider())
    ctx.set_language("uk")
    for i in range(30):
        ctx.vocab_repo.add_base_word(f"word{i:02d}", f"слово{i:02d}")
    register_all_handlers(ctx)
    return bot, ctx, sent, edits


def _to(sent, telegram_id):
    return [m for m in sent if m["chat_id"] == telegram_id]


def _user(ctx, telegram_id) -> User:
    return user_store.find_user(ctx.db, telegram_id)


# --- users, languages -----------------------------------------------------------------


def test_a_second_user_gets_their_own_profile_and_chooses_their_language(two_users):
    bot, ctx, sent, edits = two_users
    bot.process_new_updates([_message(FRIEND, "/start")])
    friend = _user(ctx, FRIEND)
    assert friend is not None and friend.id != ctx.owner.id
    assert "Якою мовою" in _to(sent, FRIEND)[-1]["text"]  # onboarding, only for the new user

    bot.process_new_updates([_callback(FRIEND, "lang:ru")])
    assert _user(ctx, FRIEND).language == "ru"
    assert _user(ctx, OWNER).language == "uk"

    sent.clear()
    bot.process_new_updates([_message(FRIEND, "/help"), _message(OWNER, "/help")])
    assert "Что умеет бот" in _to(sent, FRIEND)[0]["text"]
    assert "Що вміє бот" in _to(sent, OWNER)[0]["text"]


def test_two_users_have_separate_packs_and_learned_words(two_users):
    bot, ctx, sent, edits = two_users
    bot.process_new_updates([_message(FRIEND, "/start"), _callback(FRIEND, "lang:ru")])
    friend = _user(ctx, FRIEND)

    bot.process_new_updates([_message(OWNER, "/today"), _message(FRIEND, "/today")])
    owner_pack = ctx.vocab_repo.get_active_pack(ctx.owner.id)
    friend_pack = ctx.vocab_repo.get_active_pack(friend.id)
    assert owner_pack.id != friend_pack.id

    bot.process_new_updates([_callback(FRIEND, "v:pack:yes")])
    assert ctx.vocab_repo.count_learned(friend.id) == len(friend_pack.word_ids)
    assert ctx.vocab_repo.count_learned(ctx.owner.id) == 0
    assert ctx.vocab_repo.get_active_pack(ctx.owner.id).id == owner_pack.id  # untouched
    # the friend's next pack moves on; the owner's words are still all new
    next_pack = ctx.vocab_repo.get_active_pack(friend.id)
    fresh = [w for w in ctx.vocab_repo.get_words_by_ids(next_pack.word_ids, friend.id) if not w.is_learned]
    assert fresh and not {w.id for w in fresh} & set(friend_pack.word_ids)
    assert ctx.vocab_repo.counts_by_status(ctx.owner.id) == {"new": 30}


def test_language_switch_keeps_progress_and_does_not_touch_the_other_user(two_users):
    bot, ctx, sent, edits = two_users
    bot.process_new_updates([_message(FRIEND, "/start"), _callback(FRIEND, "lang:uk")])
    bot.process_new_updates([_message(FRIEND, "/today"), _callback(FRIEND, "v:pack:yes")])
    friend = _user(ctx, FRIEND)
    learned = ctx.vocab_repo.count_learned(friend.id)
    assert learned > 0

    bot.process_new_updates([_callback(FRIEND, "lang:ru")])
    assert ctx.vocab_repo.count_learned(friend.id) == learned
    assert _user(ctx, OWNER).language == "uk"
    assert ctx.vocab_repo.count_learned(ctx.owner.id) == 0


def test_grammar_terms_practice_and_reminders_are_per_user(two_users):
    bot, ctx, sent, edits = two_users
    friend = user_store.get_or_create_user(ctx.db, FRIEND)
    grammar = ctx.grammar_repo
    topic = grammar.list_topics()[0]
    terms = TermsRepository(ctx.db)
    term_ids = [t.id for t in terms.get_all()]

    with current_user.acting_as(friend):
        grammar.record_attempt(topic.id, "choice", True, datetime(2026, 1, 1))
        grammar.complete_topic(topic.id, datetime(2026, 1, 1))
        grammar.add_to_review(topic.id)
        if term_ids:
            terms.set_status(term_ids[0], "learned")
    ctx.notif_repo.set_enabled(friend.id, False)

    assert grammar.get_topic(topic.id).status == "not_started"  # the owner, outside any binding
    assert grammar.review_queue() == []
    assert grammar.counts_by_status().get("completed", 0) == 0
    assert ctx.notif_repo.get_settings(ctx.owner.id).enabled
    with current_user.acting_as(friend):
        assert grammar.get_topic(topic.id).status == "completed"
        assert grammar.review_queue() == [topic.id]
        if term_ids:
            assert terms.counts()[0] == 1
    if term_ids:
        assert terms.counts()[0] == 0


def test_practice_progress_is_per_user(db):
    repo = PracticeRepository(db)
    repo.sync_prepared("blitz", [("t1", {"q": "a"}), ("t2", {"q": "b"})])
    second = user_store.get_or_create_user(db, 4242)
    task = repo.unseen_tasks(1, "blitz", 10)[0]
    repo.record_answer(1, task.id, False, datetime(2026, 1, 1))
    assert repo.count_mistakes(1) == 1
    assert repo.count_mistakes(second.id) == 0
    assert len(repo.unseen_tasks(second.id, "blitz", 10)) == 2


# --- the shared dictionary ----------------------------------------------------------------


def test_a_word_added_by_hand_is_shared_in_the_dictionary_but_progress_stays_personal(db):
    repo = VocabRepository(db)
    owner_id = 1
    friend = user_store.get_or_create_user(db, 4242)
    mine = repo.add_word(owner_id, "serendipity", "щаслива випадковість")
    assert repo.find_word(friend.id, "serendipity") is None  # not in the friend's words
    assert repo.find_in_dictionary("Serendipity", friend.id).id == mine.id

    theirs = repo.add_word(friend.id, "serendipity", "інший переклад")
    assert theirs.id == mine.id  # no duplicate row
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM words WHERE english = 'serendipity'").fetchone()[0] == 1
    assert theirs.translation == "щаслива випадковість"

    repo.set_learned(mine.id, True, user_id=owner_id)
    assert repo.get_word(mine.id, owner_id).is_learned
    assert not repo.get_word(mine.id, friend.id).is_learned


def test_hand_added_words_go_only_into_the_packs_of_who_added_them(db):
    repo = VocabRepository(db)
    repo.add_base_word("base", "база")
    friend = user_store.get_or_create_user(db, 4242)
    repo.add_word(1, "mine", "моє")
    assert {w.english for w in repo.get_unlearned_words(1, 10)} == {"base", "mine"}
    assert {w.english for w in repo.get_unlearned_words(friend.id, 10)} == {"base"}
    assert repo.get_unlearned_words(1, 10)[0].english == "mine"  # added by hand: first


def test_srs_reviews_and_sentence_rotation_are_per_user(db):
    repo = VocabRepository(db)
    word = repo.add_base_word("go", "йти")
    sentence = repo.add_sentence(word.id, "I ___ home.", "go", "Я йду додому.", "prepared")
    friend = user_store.get_or_create_user(db, 4242)
    repo.update_srs_fields(word.id, interval=6, ease_factor=2.6, repetitions=2, due_date=datetime(2026, 1, 7).date(),
                           status="review", last_reviewed_at=datetime(2026, 1, 1), user_id=1)
    repo.log_review(word.id, datetime(2026, 1, 1).date(), "write", 5, user_id=1)
    repo.mark_sentence_shown(sentence.id, user_id=1)

    assert repo.get_word(word.id, 1).repetitions == 2
    assert repo.get_word(word.id, friend.id).repetitions == 0
    assert repo.recent_accuracy(1, 10) == 1.0
    assert repo.recent_accuracy(friend.id, 10) is None
    assert repo.get_sentences(word.id, 1)[0].times_shown == 1
    assert repo.get_sentences(word.id, friend.id)[0].times_shown == 0


def test_adding_a_word_someone_else_added_skips_the_ai(two_users, monkeypatch):
    bot, ctx, sent, edits = two_users
    ctx.vocab_repo.add_word(ctx.owner.id, "serendipity", "щаслива випадковість")
    bot.process_new_updates([_message(FRIEND, "/start"), _callback(FRIEND, "lang:uk")])
    monkeypatch.setattr(ctx.provider, "check_word", lambda *a, **k: pytest.fail("AI must not be asked"))

    bot.process_new_updates([_message(FRIEND, "/add")])
    bot.process_new_updates([_message(FRIEND, "serendipity")])

    friend = _user(ctx, FRIEND)
    assert ctx.vocab_repo.find_word(friend.id, "serendipity") is not None
    assert any("Додано: serendipity" in (m["text"] or "") for m in _to(sent, FRIEND))


# --- access ---------------------------------------------------------------------------------


def test_a_stranger_asks_for_access_and_the_owner_lets_them_in(two_users):
    bot, ctx, sent, edits = two_users
    bot.process_new_updates([_message(STRANGER, "/today")])
    assert user_store.find_user(ctx.db, STRANGER) is None  # no profile without access
    assert "Запит на доступ" in _to(sent, STRANGER)[-1]["text"]
    request = _to(sent, OWNER)[-1]
    assert str(STRANGER) in request["text"]

    bot.process_new_updates([_message(STRANGER, "/today")])  # asking again: no second request
    assert len([m for m in _to(sent, OWNER) if str(STRANGER) in (m["text"] or "")]) == 1

    bot.process_new_updates([_callback(FRIEND, f"access:allow:{STRANGER}")])  # only the owner decides
    assert not user_store.is_allowed(ctx.db, STRANGER)
    bot.process_new_updates([_callback(OWNER, f"access:allow:{STRANGER}")])
    assert user_store.is_allowed(ctx.db, STRANGER)
    assert "Доступ відкрито" in _to(sent, STRANGER)[-1]["text"]

    bot.process_new_updates([_message(STRANGER, "/start")])
    assert user_store.find_user(ctx.db, STRANGER) is not None

    bot.process_new_updates([_callback(OWNER, f"access:revoke:{STRANGER}")])
    assert not user_store.is_allowed(ctx.db, STRANGER)


def test_a_stranger_never_acts_as_the_owner(two_users):
    bot, ctx, sent, edits = two_users
    seen = []

    @bot.message_handler(commands=["whoami"])
    def whoami(message):
        seen.append(ctx.user.id)

    bot.process_new_updates([_message(STRANGER, "/whoami")])
    assert seen == [tg_context.GUEST_USER_ID]


def test_users_command_is_for_the_owner_only(two_users):
    bot, ctx, sent, edits = two_users
    bot.process_new_updates([_message(FRIEND, "/start"), _message(FRIEND, "/users")])
    assert not any("Користувачі бота" in (m["text"] or "") for m in sent)
    bot.process_new_updates([_message(OWNER, "/users")])
    assert "Користувачі бота" in _to(sent, OWNER)[-1]["text"]
    assert str(FRIEND) in _to(sent, OWNER)[-1]["text"]


# --- parallel updates, reminders ------------------------------------------------------------


def test_parallel_updates_of_different_users_each_run_as_their_own_user(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ALLOWED_TELEGRAM_USER_ID", OWNER)
    monkeypatch.setattr(config, "ALLOWED_TELEGRAM_USER_IDS", frozenset({FRIEND}))
    bot = telebot.TeleBot("123456:TEST-TOKEN", parse_mode=None, threaded=True, num_threads=4)
    _fake_network(bot, [], [])
    ctx = build_context(bot, db_path=str(tmp_path / "threads.db"), provider=FakeProvider())
    seen, lock = [], threading.Lock()

    @bot.message_handler(commands=["probe"])
    def probe(message):
        first = ctx.user.telegram_id
        time.sleep(0.005)  # let the other users' tasks interleave
        with lock:
            seen.append((message.from_user.id, first, ctx.user.telegram_id, ctx.lang))

    updates = [_message(OWNER if i % 2 else FRIEND, "/probe") for i in range(40)]
    bot.process_new_updates(updates)
    deadline = time.time() + 10
    while len(seen) < len(updates) and time.time() < deadline:
        time.sleep(0.01)
    bot.worker_pool.close()

    assert len(seen) == len(updates)
    assert all(sender == first == last for sender, first, last, _ in seen)


def test_reminders_go_to_every_user_in_their_language_with_their_own_settings(db):
    vocab = VocabRepository(db)
    vocab.add_base_word("apple", "яблуко")
    with db.connect() as conn:
        conn.execute("UPDATE users SET language = 'uk' WHERE id = 1")
        conn.commit()
    ru_user = user_store.get_or_create_user(db, 4242)
    user_store.set_language(db, ru_user.id, "ru")
    ru_user.language = "ru"
    off_user = user_store.get_or_create_user(db, 4343)
    notif = NotificationRepository(db)
    notif.set_enabled(off_user.id, False)
    notif.set_streak_reminder(1, False)
    notif.set_streak_reminder(ru_user.id, False)
    notif.set_streak_reminder(off_user.id, False)
    sent = []

    class Bot:
        def send_message(self, chat_id, text, **kwargs):
            sent.append((chat_id, text))

    owner = User(id=1, telegram_id=1, language="uk")
    scheduler = NotificationScheduler(Bot(), lambda: [owner, ru_user, off_user], notif, vocab)
    scheduler._tick()

    assert sorted(chat for chat, _ in sent) == [1, 4242]
    assert notif.get_settings(1).last_sent_at is not None
    assert notif.get_settings(ru_user.id).last_sent_at is not None
    assert notif.get_settings(off_user.id).last_sent_at is None


# --- migration of a single-user database -----------------------------------------------------


def test_single_user_database_is_migrated_to_the_owner(tmp_path):
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE users (id INTEGER PRIMARY KEY, telegram_id INTEGER UNIQUE NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP, language TEXT);
        INSERT INTO users (telegram_id, language) VALUES (555, 'uk');
        CREATE TABLE words (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, english TEXT NOT NULL,
            translation TEXT NOT NULL, example TEXT, status TEXT NOT NULL DEFAULT 'new',
            interval INTEGER NOT NULL DEFAULT 0, ease_factor REAL NOT NULL DEFAULT 2.5,
            repetitions INTEGER NOT NULL DEFAULT 0, due_date DATE, last_reviewed_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP, learned_at DATETIME,
            UNIQUE(user_id, english COLLATE NOCASE));
        INSERT INTO words (user_id, english, translation, status, interval, repetitions, due_date, learned_at)
            VALUES (1, 'go', 'йти', 'review', 6, 2, '2026-01-07', '2026-01-01T10:00:00');
        INSERT INTO words (user_id, english, translation) VALUES (1, 'see', 'бачити');
        CREATE TABLE review_logs (id INTEGER PRIMARY KEY, word_id INTEGER NOT NULL, session_date DATE NOT NULL,
            exercise_type TEXT NOT NULL, quality INTEGER NOT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP);
        INSERT INTO review_logs (word_id, session_date, exercise_type, quality) VALUES (1, '2026-01-01', 'write', 5);
        CREATE TABLE grammar_topics (id INTEGER PRIMARY KEY, title TEXT NOT NULL, rule_text TEXT, examples TEXT,
            order_index INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'not_started',
            correct_streak INTEGER NOT NULL DEFAULT 0, last_practiced_at DATETIME);
        INSERT INTO grammar_topics (title, order_index, status) VALUES ('Unit 1', 1, 'completed');
        INSERT INTO grammar_topics (title, order_index) VALUES ('Unit 2', 2);
        CREATE TABLE grammar_attempts (id INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL, exercise_type TEXT NOT NULL,
            is_correct INTEGER NOT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP);
        INSERT INTO grammar_attempts (topic_id, exercise_type, is_correct) VALUES (1, 'choice', 1);
        CREATE TABLE grammar_review_queue (id INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL UNIQUE,
            added_at DATETIME DEFAULT CURRENT_TIMESTAMP);
        INSERT INTO grammar_review_queue (topic_id) VALUES (2);
        CREATE TABLE professional_terms (id INTEGER PRIMARY KEY, term_ru TEXT NOT NULL UNIQUE, term_en TEXT NOT NULL,
            context TEXT, source TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP);
        INSERT INTO professional_terms (term_ru, term_en, source, status) VALUES ('функция', 'function', 's', 'learned');
        """
    )
    conn.commit()
    conn.close()

    db = Database(path)
    db.init_schema()
    db.init_schema()  # a second start changes nothing

    vocab = VocabRepository(db)
    go = vocab.find_word(1, "go")
    assert (go.status, go.interval, go.repetitions, go.is_learned) == ("review", 6, 2, True)
    assert vocab.find_word(1, "see").status == "new"
    assert vocab.count_learned(1) == 1
    assert vocab.recent_accuracy(1, 10) == 1.0
    grammar = GrammarRepository(db)
    assert [t.status for t in grammar.list_topics()] == ["completed", "not_started"]
    assert grammar.review_queue() == [2]
    with db.connect() as c:
        assert c.execute("SELECT user_id FROM grammar_attempts").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM user_words").fetchone()[0] == 1
    assert TermsRepository(db).counts() == (1, 1)

    friend = user_store.get_or_create_user(db, 4242)
    assert vocab.count_learned(friend.id) == 0
    assert vocab.count_words(friend.id) == 2  # the base is shared
    with current_user.acting_as(friend):
        assert [t.status for t in grammar.list_topics()] == ["not_started", "not_started"]
        assert grammar.review_queue() == []
        assert TermsRepository(db).counts() == (0, 1)


def test_practice_menu_intro_names_the_mix_button_in_the_users_language(two_users):
    bot, ctx, sent, edits = two_users
    bot.process_new_updates([_message(FRIEND, "/start"), _callback(FRIEND, "lang:ru")])
    sent.clear()
    bot.process_new_updates([_message(FRIEND, "/practice"), _message(OWNER, "/practice")])
    assert "🎲 Играть микс —" in _to(sent, FRIEND)[0]["text"]
    assert "Грати" not in _to(sent, FRIEND)[0]["text"]
    assert "🎲 Грати мікс —" in _to(sent, OWNER)[0]["text"]


@pytest.mark.parametrize("command, label", [
    ("/write", "🧱 Текст со словами пакета"),
    ("/terms", "🃏 Карточки терминов"),
])
def test_section_intros_name_menu_buttons_in_the_users_language(two_users, command, label):
    bot, ctx, sent, edits = two_users
    bot.process_new_updates([_message(FRIEND, "/start"), _callback(FRIEND, "lang:ru")])
    sent.clear()
    bot.process_new_updates([_message(FRIEND, command)])
    assert label in _to(sent, FRIEND)[0]["text"]
