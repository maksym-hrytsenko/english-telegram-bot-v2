from datetime import datetime
from unittest.mock import MagicMock

import telebot

from core.common import clock
from core.common.storage.users import get_or_create_singleton_user
from core.notifications.repository import NotificationRepository, NotificationSettings
from core.notifications.scheduler import NotificationScheduler, is_due, is_quiet_hour
from core.vocab.repository import VocabRepository


def test_is_quiet_hour_wraps_past_midnight():
    assert is_quiet_hour(23, 22, 9)
    assert is_quiet_hour(0, 22, 9)
    assert is_quiet_hour(8, 22, 9)
    assert is_quiet_hour(22, 22, 9)  # start is inclusive
    assert not is_quiet_hour(9, 22, 9)  # end is exclusive
    assert not is_quiet_hour(21, 22, 9)


def test_is_quiet_hour_same_day_range():
    assert is_quiet_hour(13, 12, 14)
    assert not is_quiet_hour(15, 12, 14)
    assert not is_quiet_hour(11, 12, 14)


def test_is_quiet_hour_zero_width_window_is_never_quiet():
    assert not is_quiet_hour(5, 10, 10)


def _settings(**overrides):
    base = dict(
        user_id=1, interval_hours=3, quiet_hours_start=22, quiet_hours_end=9,
        enabled=True, last_sent_at=None,
    )
    base.update(overrides)
    return NotificationSettings(**base)


def test_is_due_when_never_sent_before():
    assert is_due(_settings(), datetime(2026, 1, 1, 15, 0))


def test_is_due_false_when_disabled():
    assert not is_due(_settings(enabled=False), datetime(2026, 1, 1, 15, 0))


def test_is_due_false_during_quiet_hours():
    assert not is_due(_settings(last_sent_at=datetime(2026, 1, 1, 1, 0)), datetime(2026, 1, 1, 23, 0))


def test_is_due_false_before_interval_elapsed():
    assert not is_due(_settings(last_sent_at=datetime(2026, 1, 1, 13, 0)), datetime(2026, 1, 1, 14, 0))


def test_is_due_true_after_interval_elapsed():
    assert is_due(_settings(last_sent_at=datetime(2026, 1, 1, 10, 0)), datetime(2026, 1, 1, 14, 0))


def test_reminder_is_sent_with_sound_while_bot_default_is_silent(db, monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 1, 1, 15, 0))
    user = get_or_create_singleton_user(db, telegram_id=1)
    vocab_repo = VocabRepository(db)
    vocab_repo.add_word(user.id, "hello", "привіт", example="Hello there.")
    bot = MagicMock()

    NotificationScheduler(bot, user, NotificationRepository(db), vocab_repo)._tick()

    bot.send_message.assert_called_once()
    assert bot.send_message.call_args.kwargs["disable_notification"] is False


def test_bot_with_silent_default_sends_regular_messages_silently(monkeypatch):
    payloads = []
    monkeypatch.setattr(
        telebot.apihelper,
        "send_message",
        lambda token, chat_id, text, **kwargs: payloads.append(kwargs)
        or {"message_id": 1, "date": 0, "chat": {"id": chat_id, "type": "private"}, "text": text},
    )
    bot = telebot.TeleBot("123456:TEST-TOKEN", parse_mode=None, disable_notification=True)

    bot.send_message(1, "regular reply")
    bot.send_message(1, "reminder", disable_notification=False)

    assert payloads[0]["disable_notification"] is True
    assert payloads[1]["disable_notification"] is False


def test_reminder_without_stored_example_does_not_call_ai(db, monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 1, 1, 15, 0))
    user = get_or_create_singleton_user(db, telegram_id=1)
    vocab_repo = VocabRepository(db)
    vocab_repo.add_word(user.id, "hello", "привіт")
    bot = MagicMock()

    NotificationScheduler(bot, user, NotificationRepository(db), vocab_repo)._tick()

    assert bot.send_message.call_args.args[1] == "*hello* — _привіт_"
    assert vocab_repo.get_random_word(user.id).example in (None, "")
