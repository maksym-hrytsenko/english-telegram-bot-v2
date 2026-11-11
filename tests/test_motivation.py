import sqlite3
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock

from core.common import clock
from core.common.storage.db import Database
from core.common.storage.users import get_or_create_singleton_user
from core.motivation.repository import MotivationRepository
from core.motivation.streak import MEDALS, compute_streak, medals_due, next_medal
from core.notifications.repository import NotificationRepository, NotificationSettings
from core.notifications.scheduler import NotificationScheduler, streak_reminder_due
from core.vocab.repository import VocabRepository

WED = date(2026, 11, 11)  # a Wednesday


def _days(*offsets):
    return {WED - timedelta(days=o) for o in offsets}


# --- streak ---------------------------------------------------------------


def test_no_activity_is_no_streak():
    assert compute_streak(set(), WED).days == 0


def test_consecutive_days_ending_today():
    s = compute_streak(_days(0, 1, 2), WED)
    assert (s.days, s.active_today, s.frozen) == (3, True, [])


def test_streak_survives_until_today_is_over():
    s = compute_streak(_days(1, 2, 3), WED)
    assert (s.days, s.active_today) == (3, False)


def test_one_missed_day_a_week_is_frozen():
    s = compute_streak(_days(0, 1, 3, 4), WED)  # Monday (2) missed
    assert s.days == 4 and s.frozen == [WED - timedelta(days=2)]


def test_two_missed_days_in_a_row_break_the_streak():
    assert compute_streak(_days(0, 3, 4), WED).days == 1


def test_second_missed_day_in_the_same_week_breaks_the_streak():
    # Wed active, Tue missed (frozen), Mon active, Sun is the previous ISO week...
    # inside one week: Sat missed, Fri active, Thu missed -> second gap of that week
    sat = date(2026, 11, 7)
    active = {sat + timedelta(days=1), sat - timedelta(days=1), sat - timedelta(days=3)}  # Sun, Fri, Wed
    s = compute_streak(active, sat + timedelta(days=1))
    assert s.days == 2  # Sun + Fri; Thu is the 2nd gap of the same week


def test_freeze_resets_each_iso_week():
    # Wed 11.11 active, Tue missed, Mon active | Sun active, Sat missed, Fri active
    active = _days(0, 2, 3, 5)
    s = compute_streak(active, WED)
    assert s.days == 4 and len(s.frozen) == 2


def test_medals_due_only_once():
    assert [m.days for m in medals_due(7, set())] == [3, 7]
    assert [m.days for m in medals_due(7, {"streak_3"})] == [7]
    assert next_medal(7).days == 14
    assert next_medal(400) is None


# --- repository ----------------------------------------------------------


def test_record_activity_is_true_only_for_the_first_answer_of_a_day(db):
    repo = MotivationRepository(db)
    assert repo.record_activity(1, WED)
    assert not repo.record_activity(1, WED)
    assert repo.active_days(1) == {WED}


def test_award_is_once(db):
    repo = MotivationRepository(db)
    assert repo.award(1, "streak_3")
    assert not repo.award(1, "streak_3")
    assert set(repo.awarded(1)) == {"streak_3"}


# --- streak reminder -------------------------------------------------------


def _settings(**overrides):
    base = dict(
        user_id=1, interval_hours=3, quiet_hours_start=22, quiet_hours_end=9, enabled=True,
        last_sent_at=None, streak_reminder_enabled=True, streak_reminder_hour=19, streak_reminded_on=None,
    )
    base.update(overrides)
    return NotificationSettings(**base)


def test_streak_reminder_due_rules():
    evening = datetime(2026, 11, 11, 19, 30)
    assert streak_reminder_due(_settings(), evening, active_today=False)
    assert not streak_reminder_due(_settings(), evening, active_today=True)
    assert not streak_reminder_due(_settings(), datetime(2026, 11, 11, 18, 59), active_today=False)
    assert not streak_reminder_due(_settings(streak_reminded_on=evening.date()), evening, active_today=False)
    assert not streak_reminder_due(_settings(streak_reminder_enabled=False), evening, active_today=False)
    assert not streak_reminder_due(_settings(), datetime(2026, 11, 11, 23, 0), active_today=False)  # quiet


def test_scheduler_sends_the_streak_reminder_once_a_day(db, monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 11, 11, 19, 5))
    user = get_or_create_singleton_user(db, telegram_id=1)
    notif = NotificationRepository(db)
    notif.set_enabled(user.id, False)  # word reminders off: only the streak one is in play
    motivation = MotivationRepository(db)
    motivation.record_activity(user.id, date(2026, 11, 10))
    motivation.record_activity(user.id, date(2026, 11, 9))
    bot = MagicMock()
    scheduler = NotificationScheduler(bot, user, notif, VocabRepository(db), motivation)

    scheduler._tick()
    scheduler._tick()

    bot.send_message.assert_called_once()
    assert "Серія: 2 дн." in bot.send_message.call_args.args[1]
    assert notif.get_settings(user.id).streak_reminded_on == date(2026, 11, 11)


def test_scheduler_skips_the_streak_reminder_after_studying_today(db, monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 11, 11, 20, 0))
    user = get_or_create_singleton_user(db, telegram_id=1)
    notif = NotificationRepository(db)
    notif.set_enabled(user.id, False)
    motivation = MotivationRepository(db)
    motivation.record_activity(user.id, date(2026, 11, 11))
    bot = MagicMock()

    NotificationScheduler(bot, user, notif, VocabRepository(db), motivation)._tick()

    bot.send_message.assert_not_called()


def test_old_database_gets_the_motivation_tables_and_columns(tmp_path):
    path = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE notification_settings (user_id INTEGER PRIMARY KEY, interval_hours INTEGER NOT NULL DEFAULT 3, "
        "quiet_hours_start INTEGER NOT NULL DEFAULT 22, quiet_hours_end INTEGER NOT NULL DEFAULT 9, "
        "enabled INTEGER NOT NULL DEFAULT 1, last_sent_at DATETIME);"
        "INSERT INTO notification_settings (user_id) VALUES (1);"
    )
    conn.commit()
    conn.close()

    db = Database(path)
    db.init_schema()
    get_or_create_singleton_user(db, telegram_id=1)

    settings = NotificationRepository(db).get_settings(1)
    assert settings.streak_reminder_enabled and settings.streak_reminder_hour == 19
    assert MotivationRepository(db).record_activity(1, WED)
