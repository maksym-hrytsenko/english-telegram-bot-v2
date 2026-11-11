from dataclasses import dataclass
from datetime import date, datetime

from core.common.storage.db import Database


@dataclass
class NotificationSettings:
    user_id: int
    interval_hours: int
    quiet_hours_start: int
    quiet_hours_end: int
    enabled: bool
    last_sent_at: datetime | None
    streak_reminder_enabled: bool = True
    streak_reminder_hour: int = 19
    streak_reminded_on: date | None = None


def _parse_datetime(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _row_to_settings(row) -> NotificationSettings:
    return NotificationSettings(
        user_id=row["user_id"],
        interval_hours=row["interval_hours"],
        quiet_hours_start=row["quiet_hours_start"],
        quiet_hours_end=row["quiet_hours_end"],
        enabled=bool(row["enabled"]),
        last_sent_at=_parse_datetime(row["last_sent_at"]),
        streak_reminder_enabled=bool(row["streak_reminder_enabled"]),
        streak_reminder_hour=row["streak_reminder_hour"],
        streak_reminded_on=date.fromisoformat(row["streak_reminded_on"]) if row["streak_reminded_on"] else None,
    )


class NotificationRepository:
    def __init__(self, db: Database):
        self.db = db

    def get_settings(self, user_id: int) -> NotificationSettings:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM notification_settings WHERE user_id = ?", (user_id,)
            ).fetchone()
            if row is None:
                conn.execute("INSERT INTO notification_settings (user_id) VALUES (?)", (user_id,))
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM notification_settings WHERE user_id = ?", (user_id,)
                ).fetchone()
            return _row_to_settings(row)

    def set_enabled(self, user_id: int, enabled: bool) -> NotificationSettings:
        self.get_settings(user_id)
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE notification_settings SET enabled = ? WHERE user_id = ?",
                (int(enabled), user_id),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM notification_settings WHERE user_id = ?", (user_id,)
            ).fetchone()
            return _row_to_settings(row)

    def set_interval(self, user_id: int, interval_hours: int) -> NotificationSettings:
        self.get_settings(user_id)
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE notification_settings SET interval_hours = ? WHERE user_id = ?",
                (interval_hours, user_id),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM notification_settings WHERE user_id = ?", (user_id,)
            ).fetchone()
            return _row_to_settings(row)

    def set_quiet_hours(self, user_id: int, quiet_hours_start: int, quiet_hours_end: int) -> NotificationSettings:
        self.get_settings(user_id)
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE notification_settings SET quiet_hours_start = ?, quiet_hours_end = ? "
                "WHERE user_id = ?",
                (quiet_hours_start, quiet_hours_end, user_id),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM notification_settings WHERE user_id = ?", (user_id,)
            ).fetchone()
            return _row_to_settings(row)

    def mark_sent(self, user_id: int, sent_at: datetime) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE notification_settings SET last_sent_at = ? WHERE user_id = ?",
                (sent_at.isoformat(), user_id),
            )
            conn.commit()

    def _update(self, user_id: int, **fields) -> NotificationSettings:
        self.get_settings(user_id)
        assignments = ", ".join(f"{name} = ?" for name in fields)
        with self.db.connect() as conn:
            conn.execute(
                f"UPDATE notification_settings SET {assignments} WHERE user_id = ?", (*fields.values(), user_id)
            )
            conn.commit()
        return self.get_settings(user_id)

    def set_streak_reminder(self, user_id: int, enabled: bool) -> NotificationSettings:
        return self._update(user_id, streak_reminder_enabled=int(enabled))

    def set_streak_reminder_hour(self, user_id: int, hour: int) -> NotificationSettings:
        return self._update(user_id, streak_reminder_hour=hour % 24)

    def mark_streak_reminded(self, user_id: int, day: date) -> None:
        self._update(user_id, streak_reminded_on=day.isoformat())
