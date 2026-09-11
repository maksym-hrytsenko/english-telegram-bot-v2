from datetime import date, datetime
from zoneinfo import ZoneInfo

import config

_TZ = ZoneInfo(config.TIMEZONE)


def now() -> datetime:
    """Naive datetime for the current wall-clock time in config.TIMEZONE —
    independent of the host machine's own system timezone, so "today" and
    "quiet hours" behave the same on a Mac or on a server in another zone."""
    return datetime.now(_TZ).replace(tzinfo=None)


def today() -> date:
    return now().date()


def current_hour() -> int:
    return now().hour
