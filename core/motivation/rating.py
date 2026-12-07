"""Weekly rating: who did more this week (SPEC.md 11.2). No Telegram here.

A week is Monday to Sunday. Points come only from real work (answers, active
days, finished grammar units, written texts). Learned words are shown and
compared but give no points: "✅ Пакет вивчено" is a single tap.
"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from html import escape

from core.common.i18n import t
from core.common.models import User
from core.common.storage.db import Database
from core.common.storage.users import list_users

POINTS_DAY = 10
POINTS_UNIT = 20
POINTS_TEXT = 20
MAX_ROWS = 10
BAR_LENGTH = 10
_PLACES = {1: "🥇", 2: "🥈", 3: "🥉"}


@dataclass(frozen=True)
class Score:
    user_id: int
    name: str
    answers: int = 0
    days: int = 0
    words: int = 0
    units: int = 0
    texts: int = 0

    @property
    def points(self) -> int:
        return self.answers + self.days * POINTS_DAY + self.units * POINTS_UNIT + self.texts * POINTS_TEXT

    @property
    def active(self) -> bool:
        return bool(self.points or self.words)


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _public_names(names: dict[int, str | None]) -> dict[int, str]:
    """What other users see: the first name only (the full one when two
    people share it), never the @username or the Telegram id."""
    full = {uid: re.sub(r"\s*\(@\w+\)$", "", name or "").strip() for uid, name in names.items()}
    first = {uid: name.split()[0] if name else "" for uid, name in full.items()}
    repeated = Counter(first.values())
    return {uid: (full[uid] if repeated[first[uid]] > 1 else first[uid]) for uid in names}


class RatingRepository:
    """`has_access(telegram_id)`: people whose access was closed drop out."""

    def __init__(self, db: Database, has_access: Callable[[int], bool] = lambda telegram_id: True):
        self.db = db
        self._has_access = has_access

    def is_participant(self, user_id: int) -> bool:
        with self.db.connect() as conn:
            row = conn.execute("SELECT rating_enabled FROM users WHERE id = ?", (user_id,)).fetchone()
        return bool(row and row["rating_enabled"])

    def set_participant(self, user_id: int, enabled: bool) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE users SET rating_enabled = ? WHERE id = ?", (int(enabled), user_id))
            conn.commit()

    def sent_week(self, user_id: int) -> date | None:
        """Monday of the week in which the user last got the results."""
        with self.db.connect() as conn:
            row = conn.execute("SELECT rating_sent_week FROM users WHERE id = ?", (user_id,)).fetchone()
        return date.fromisoformat(row["rating_sent_week"]) if row and row["rating_sent_week"] else None

    def mark_sent(self, user_id: int, week: date) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE users SET rating_sent_week = ? WHERE id = ?", (week.isoformat(), user_id))
            conn.commit()

    def participants(self) -> list[User]:
        with self.db.connect() as conn:
            enabled = {r["id"] for r in conn.execute("SELECT id FROM users WHERE rating_enabled = 1")}
        return [u for u in list_users(self.db) if u.id in enabled and self._has_access(u.telegram_id)]

    def week_scores(self, monday: date) -> list[Score]:
        """Every participant, best first."""
        ids = [u.id for u in self.participants()]
        period = (monday.isoformat(), (monday + timedelta(days=6)).isoformat())
        with self.db.connect() as conn:
            def per_user(query: str) -> dict[int, int]:
                return {r["user_id"]: r["n"] for r in conn.execute(query, period)}

            answers = per_user("SELECT user_id, SUM(answers) AS n FROM daily_activity "
                               "WHERE date BETWEEN ? AND ? GROUP BY user_id")
            days = per_user("SELECT user_id, COUNT(*) AS n FROM daily_activity "
                            "WHERE date BETWEEN ? AND ? GROUP BY user_id")
            words = per_user("SELECT user_id, COUNT(*) AS n FROM user_words "
                             "WHERE substr(first_learned_at, 1, 10) BETWEEN ? AND ? GROUP BY user_id")
            units = per_user("SELECT user_id, COUNT(*) AS n FROM user_grammar_topics "
                             "WHERE substr(completed_at, 1, 10) BETWEEN ? AND ? GROUP BY user_id")
            texts = per_user("SELECT user_id, COUNT(*) AS n FROM writing_submissions "
                             "WHERE substr(created_at, 1, 10) BETWEEN ? AND ? GROUP BY user_id")
            stored = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM users")}
        names = _public_names({uid: stored.get(uid) for uid in ids})
        scores = [
            Score(uid, names[uid], answers.get(uid, 0), days.get(uid, 0), words.get(uid, 0),
                  units.get(uid, 0), texts.get(uid, 0))
            for uid in ids
        ]
        return sorted(scores, key=lambda s: (-s.points, -s.words, s.user_id))


# --- text (HTML) -----------------------------------------------------------------


def _name(score: Score, viewer_id: int) -> str:
    name = escape(score.name) or t("Учасник {n}", n=score.user_id)
    return t("{name} (ти)", name=name) if score.user_id == viewer_id else name


def _place(scores: list[Score], score: Score) -> int:
    """Equal points share a place."""
    return 1 + sum(other.points > score.points for other in scores)


def _row(scores: list[Score], score: Score, viewer_id: int) -> str:
    place = _place(scores, score)
    mark = _PLACES.get(place, f"{place}.") if score.points else "💤"
    top = scores[0].points
    filled = max(1, round(BAR_LENGTH * score.points / top)) if score.points else 0
    lines = [
        f"{mark} <b>{_name(score, viewer_id)}</b> · " + t("балів: {n}", n=score.points),
        "▓" * filled + "░" * (BAR_LENGTH - filled),
    ]
    if score.active:
        lines.append(f"✏️ {score.answers}  📅 {score.days}/7  📚 {score.words}  📖 {score.units}  📝 {score.texts}")
    return "\n".join(lines)


def _best_lines(scores: list[Score], viewer_id: int) -> list[str]:
    lines = []
    for title, field in (
        (t("✏️ Вправи"), "answers"), (t("📅 Дні занять"), "days"), (t("📚 Нові вивчені слова"), "words"),
        (t("📖 Юніти граматики"), "units"), (t("📝 Тексти"), "texts"),
    ):
        best = max(getattr(s, field) for s in scores)
        if best:
            winners = ", ".join(_name(s, viewer_id) for s in scores if getattr(s, field) == best)
            lines.append(f"{title}: <b>{winners}</b> — {best}")
    return lines


def _gap_line(scores: list[Score], viewer_id: int, finished: bool) -> str | None:
    mine = next((s for s in scores if s.user_id == viewer_id), None)
    if mine is None or len(scores) < 2:
        return None
    top = scores[0].points
    if mine.points < top:
        if finished:
            return t("До першого місця забракло балів: {n}. Новий тиждень — новий шанс 💪", n=top - mine.points)
        return t("До першого місця бракує балів: {n} 💪", n=top - mine.points)
    second = max(s.points for s in scores if s.user_id != viewer_id)
    if second == top:
        return t("Перше місце поділено: балів порівну 🤝")
    if finished:
        return t("Перемога твоя! Відрив у балах: {n} 🎉", n=top - second)
    return t("Ти попереду! Відрив у балах: {n} 🔥", n=top - second)


def rating_text(scores: list[Score], monday: date, viewer_id: int, finished: bool) -> str:
    title = t("🏆 Підсумки тижня") if finished else t("🏆 Рейтинг тижня")
    header = f"<b>{title}</b>\n{monday:%d.%m} – {monday + timedelta(days=6):%d.%m}"
    if not any(s.active for s in scores):
        empty = t("Того тижня ніхто не займався.") if finished else t("Цього тижня ще ніхто не займався. Перша вправа — і ти лідер!")
        return f"{header}\n\n{empty}"
    shown = [s for i, s in enumerate(scores) if i < MAX_ROWS or s.user_id == viewer_id]
    parts = [header, "\n\n".join(_row(scores, s, viewer_id) for s in shown)]
    parts.append("\n".join([f"<b>{t('Хто найкращий у чому')}</b>", *_best_lines(scores, viewer_id)]))
    gap = _gap_line(scores, viewer_id, finished)
    if gap:
        parts.append(gap)
    parts.append("<i>" + t("Бали: вправа 1, день занять {day}, юніт граматики {unit}, текст {text}. Слова балів не дають.",
                           day=POINTS_DAY, unit=POINTS_UNIT, text=POINTS_TEXT) + "</i>")
    return "\n\n".join(parts)
