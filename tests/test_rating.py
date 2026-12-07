"""Weekly rating (SPEC.md 11.2)."""

import sqlite3
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock

import pytest
import telebot

from core.common import clock
from core.common.storage import users as user_store
from core.common.storage.db import Database
from core.motivation.rating import RatingRepository, rating_text, week_start
from core.motivation.repository import MotivationRepository
from core.notifications.repository import NotificationRepository
from core.notifications.scheduler import NotificationScheduler
from core.vocab.repository import VocabRepository
from tests.test_multi_user import FRIEND, OWNER, _callback, _message, _to, two_users  # noqa: F401

MONDAY = date(2026, 12, 7)
NEXT_MONDAY = MONDAY + timedelta(days=7)


def _answers(db, user_id, day, count):
    for _ in range(count):
        MotivationRepository(db).record_activity(user_id, day)


@pytest.fixture
def pair(db):
    owner = user_store.get_or_create_user(db, 1, "Max Owner (@max)")
    friend = user_store.get_or_create_user(db, 2, "Olena <b> (@olena)")
    return owner, friend


def _scheduler(db, bot):
    notif = NotificationRepository(db)
    for user in user_store.list_users(db):
        notif.set_enabled(user.id, False)
    return NotificationScheduler(bot, lambda: user_store.list_users(db), notif, VocabRepository(db),
                                 None, RatingRepository(db))


def test_scores_count_only_the_week_and_keep_users_apart(db, pair):
    owner, friend = pair
    _answers(db, owner.id, MONDAY - timedelta(days=1), 50)  # Sunday before
    _answers(db, owner.id, MONDAY, 3)
    _answers(db, friend.id, MONDAY, 5)
    _answers(db, friend.id, MONDAY + timedelta(days=6), 1)
    _answers(db, friend.id, NEXT_MONDAY, 50)

    first, second = RatingRepository(db).week_scores(MONDAY)

    assert (first.user_id, first.answers, first.days, first.points) == (friend.id, 6, 2, 26)
    assert (second.user_id, second.answers, second.days, second.points) == (owner.id, 3, 1, 13)
    assert week_start(MONDAY + timedelta(days=6)) == MONDAY


def test_repeated_words_are_not_new_and_words_give_no_points(db, pair):
    owner, _ = pair
    vocab = VocabRepository(db)
    old, new = (vocab.add_word(owner.id, w, w) for w in ("old", "new"))
    vocab.mark_words_learned([old.id], datetime(2026, 12, 1, 12), owner.id)
    vocab.mark_words_learned([old.id, new.id], datetime(2026, 12, 8, 12), owner.id)

    score = next(s for s in RatingRepository(db).week_scores(MONDAY) if s.user_id == owner.id)

    assert (score.words, score.points) == (1, 0)


def test_text_shows_first_names_escaped_and_the_gap(db, pair):
    owner, friend = pair
    _answers(db, owner.id, MONDAY, 3)
    _answers(db, friend.id, MONDAY, 5)
    scores = RatingRepository(db).week_scores(MONDAY)

    text = rating_text(scores, MONDAY, owner.id, finished=False)

    assert "🥇 <b>Olena</b> · балів: 15" in text and "🥈 <b>Max (ти)</b> · балів: 13" in text
    assert "@" not in text and "Owner" not in text
    assert "бракує балів: 2" in text
    assert "Відрив у балах: 2" in rating_text(scores, MONDAY, friend.id, finished=True)


def test_same_first_name_falls_back_to_the_full_one(db):
    user_store.get_or_create_user(db, 1, "Max A")
    user_store.get_or_create_user(db, 2, "Max <B>")
    _answers(db, 1, MONDAY, 1)
    text = rating_text(RatingRepository(db).week_scores(MONDAY), MONDAY, 1, finished=False)
    assert "Max A (ти)" in text and "Max &lt;B&gt;" in text


def test_people_without_access_are_not_in_the_rating(db, pair):
    repo = RatingRepository(db, has_access=lambda telegram_id: telegram_id == 1)
    assert [s.user_id for s in repo.week_scores(MONDAY)] == [pair[0].id]


def test_results_are_sent_once_a_week_on_monday_morning(db, pair, monkeypatch):
    bot = MagicMock()
    scheduler = _scheduler(db, bot)
    moment = [datetime(2026, 12, 7, 11)]
    monkeypatch.setattr(clock, "now", lambda: moment[0])
    _answers(db, pair[0].id, MONDAY - timedelta(days=3), 5)

    scheduler._tick()  # the rating has just appeared: nothing about the week before it
    bot.send_message.assert_not_called()

    _answers(db, pair[0].id, MONDAY, 5)
    for moment[0] in (datetime(2026, 12, 13, 20), datetime(2026, 12, 14, 8, 59)):
        scheduler._tick()
    bot.send_message.assert_not_called()

    for moment[0] in (datetime(2026, 12, 14, 9), datetime(2026, 12, 14, 9, 1), datetime(2026, 12, 16, 12)):
        scheduler._tick()
    assert sorted(c.args[0] for c in bot.send_message.call_args_list) == [1, 2]
    assert all("Підсумки тижня" in c.args[1] for c in bot.send_message.call_args_list)


def test_no_results_when_nobody_studied_or_for_who_left(db, pair, monkeypatch):
    bot = MagicMock()
    scheduler = _scheduler(db, bot)
    repo = RatingRepository(db)
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 14, 10))
    for user in pair:
        repo.mark_sent(user.id, MONDAY)
    scheduler._tick()
    bot.send_message.assert_not_called()

    _answers(db, pair[0].id, MONDAY, 5)
    repo.set_participant(pair[1].id, False)
    for user in pair:
        repo.mark_sent(user.id, MONDAY)
    scheduler._tick()  # one participant left: no competition
    bot.send_message.assert_not_called()


def test_a_blocked_bot_is_not_retried_every_minute(db, pair, monkeypatch):
    bot = MagicMock()
    bot.send_message.side_effect = telebot.apihelper.ApiTelegramException(
        "sendMessage", None, {"error_code": 403, "description": "blocked"})
    scheduler = _scheduler(db, bot)
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 14, 10))
    _answers(db, pair[0].id, MONDAY, 5)
    for user in pair:
        RatingRepository(db).mark_sent(user.id, MONDAY)
    scheduler._tick()
    scheduler._tick()
    assert bot.send_message.call_count == 2  # once per user


def test_rating_in_the_bot_and_leaving_it(two_users):  # noqa: F811
    bot, ctx, sent, edits = two_users
    bot.process_new_updates([_message(FRIEND, "/rating")])
    user_store.set_language(ctx.db, user_store.find_user(ctx.db, FRIEND).id, "ru")
    _answers(ctx.db, ctx.owner.id, clock.today(), 4)

    bot.process_new_updates([_message(OWNER, "🏆 Рейтинг")])
    assert f"🥇 <b>U{OWNER} (ти)</b> · балів: 14" in _to(sent, OWNER)[-1]["text"]
    bot.process_new_updates([_message(FRIEND, "/rating")])
    assert "Рейтинг недели" in _to(sent, FRIEND)[-1]["text"]

    bot.process_new_updates([_callback(FRIEND, "rt:off")])
    assert "не участвуешь" in edits[-1]["text"]
    bot.process_new_updates([_message(OWNER, "/rating")])
    assert f"U{FRIEND}" not in _to(sent, OWNER)[-1]["text"]
    bot.process_new_updates([_callback(FRIEND, "rt:on")])
    assert f"U{FRIEND}" in edits[-1]["text"]
    bot.process_new_updates([_callback(OWNER, "rt:last")])
    assert "Підсумки тижня" in edits[-1]["text"]


def test_old_database_gets_the_rating_columns(tmp_path):
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, telegram_id INTEGER UNIQUE NOT NULL, created_at DATETIME, "
        "language TEXT, name TEXT, word_levels TEXT);"
        "INSERT INTO users (telegram_id) VALUES (1);"
        "CREATE TABLE user_words (user_id INTEGER, word_id INTEGER, status TEXT NOT NULL DEFAULT 'new', "
        "due_date DATE, learned_at DATETIME, added_at DATETIME, requested_at DATETIME, PRIMARY KEY (user_id, word_id));"
    )
    conn.commit()
    conn.close()
    db = Database(path)
    db.init_schema()
    repo = RatingRepository(db)
    assert repo.is_participant(1) and repo.sent_week(1) is None
    assert [s.words for s in repo.week_scores(MONDAY)] == [0]
