"""Study streak and medals (v1.1). Pure logic, no DB or Telegram.

A day counts as active when the user answered at least one task anywhere
(cards, pairs, translate, fill-the-blank, grammar, practice, writing). The
streak is the number of active days in a row ending today - or yesterday,
so it survives until today is actually over.

Freeze: one missed day per calendar (ISO) week doesn't break the streak, as
long as the day before it was active (so two missed days in a row always
break it). Frozen days are bridged, not counted.
"""

from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class Medal:
    days: int
    emoji: str
    title: str

    @property
    def code(self) -> str:
        return f"streak_{self.days}"

    @property
    def label(self) -> str:
        return f"{self.emoji} {self.title} — {self.days} дн. поспіль"


MEDALS: tuple[Medal, ...] = (
    Medal(3, "🌱", "Перші кроки"),
    Medal(7, "🔥", "Тиждень"),
    Medal(14, "⚡", "Два тижні"),
    Medal(30, "🥉", "Місяць"),
    Medal(50, "🥈", "П'ятдесят днів"),
    Medal(100, "🥇", "Сотня"),
    Medal(200, "💎", "Двісті днів"),
    Medal(365, "🏆", "Рік"),
)


@dataclass
class Streak:
    days: int  # active days in the streak
    frozen: list[date]  # missed days bridged by the weekly freeze
    active_today: bool


def _iso_week(d: date) -> tuple[int, int]:
    year, week, _ = d.isocalendar()
    return year, week


def compute_streak(active_days: set[date], today: date) -> Streak:
    active_today = today in active_days
    cursor = today if active_today else today - timedelta(days=1)
    count = 0
    frozen: list[date] = []
    used_weeks: set[tuple[int, int]] = set()
    while True:
        if cursor in active_days:
            count += 1
        else:
            previous = cursor - timedelta(days=1)
            week = _iso_week(cursor)
            # a gap is bridged only when the streak continues right before it
            if previous in active_days and week not in used_weeks:
                used_weeks.add(week)
                frozen.append(cursor)
            else:
                break
        cursor -= timedelta(days=1)
    if count == 0:
        frozen = []
    return Streak(days=count, frozen=frozen, active_today=active_today)


def medals_due(streak_days: int, already: set[str]) -> list[Medal]:
    """Medals the streak has reached that haven't been awarded yet."""
    return [m for m in MEDALS if streak_days >= m.days and m.code not in already]


def next_medal(streak_days: int) -> Medal | None:
    return next((m for m in MEDALS if m.days > streak_days), None)
