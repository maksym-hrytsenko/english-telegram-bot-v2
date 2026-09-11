from datetime import datetime

from core.notifications.repository import NotificationSettings
from core.notifications.scheduler import is_due, is_quiet_hour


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
