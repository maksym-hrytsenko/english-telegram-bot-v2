from core.common.i18n import t
import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

import telebot

from core.common import clock, current_user
from core.common.models import User
from core.motivation.rating import RatingRepository, rating_text, week_start
from core.motivation.repository import MotivationRepository
from core.motivation.streak import compute_streak
from core.notifications.repository import NotificationRepository, NotificationSettings
from core.vocab.repository import VocabRepository

logger = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 60
RATING_HOUR = 9  # results of the finished week: Monday from this hour


def is_quiet_hour(hour: int, quiet_start: int, quiet_end: int) -> bool:
    if quiet_start == quiet_end:
        return False
    if quiet_start < quiet_end:
        return quiet_start <= hour < quiet_end
    return hour >= quiet_start or hour < quiet_end  # window wraps past midnight


def is_due(settings: NotificationSettings, now: datetime) -> bool:
    if not settings.enabled:
        return False
    if is_quiet_hour(now.hour, settings.quiet_hours_start, settings.quiet_hours_end):
        return False
    if settings.last_sent_at is None:
        return True
    elapsed_hours = (now - settings.last_sent_at).total_seconds() / 3600
    return elapsed_hours >= settings.interval_hours


def streak_reminder_due(settings: NotificationSettings, now: datetime, active_today: bool) -> bool:
    """Once a day, from `streak_reminder_hour`, if nothing was studied today
    yet - and not during quiet hours."""
    if not settings.streak_reminder_enabled or active_today:
        return False
    if now.hour < settings.streak_reminder_hour:
        return False
    if settings.streak_reminded_on == now.date():
        return False
    return not is_quiet_hour(now.hour, settings.quiet_hours_start, settings.quiet_hours_end)


def streak_reminder_text(streak_days: int) -> str:
    if streak_days > 0:
        return (
            t('🔥 Серія: {streak_days} дн. поспіль — не перервай її!\nСьогодні ще не було жодної вправи. Кілька карток або одне тренування — і день зараховано.', streak_days=streak_days)
        )
    return t('📚 Сьогодні ще не було занять. 5 хвилин карток чи тренування — і почнеться нова серія 🔥')


class NotificationScheduler:
    """Runs in a background daemon thread inside the same bot process (no
    separate service), checking once a minute per SPEC.md section 9 - for
    every user, each with their own settings, words and language (SPEC.md
    4.3). `users`: one User, or a function returning the current users."""

    def __init__(
        self,
        bot,
        users: "User | Callable[[], list[User]]",
        notif_repo: NotificationRepository,
        vocab_repo: VocabRepository,
        motivation_repo: MotivationRepository | None = None,
        rating_repo: RatingRepository | None = None,
    ):
        self._bot = bot
        self._users = users if callable(users) else (lambda: [users])
        self._user: User | None = None  # the user being checked by the current tick
        self._notif_repo = notif_repo
        self._vocab_repo = vocab_repo
        self._motivation_repo = motivation_repo
        self._rating_repo = rating_repo
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="notification-scheduler")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._tick()
            except Exception:
                logger.exception("Notification scheduler tick failed")
            self._stop_event.wait(CHECK_INTERVAL_SECONDS)

    def _tick(self) -> None:
        for user in self._users():
            try:
                # texts in their language, repositories acting for them
                with current_user.acting_as(user):
                    self._user = user
                    self._tick_user()
            except Exception:
                logger.exception("Notification check failed for user %s", user.id)
            finally:
                self._user = None

    def _tick_user(self) -> None:
        settings = self._notif_repo.get_settings(self._user.id)
        now = clock.now()
        self._maybe_remind_streak(settings, now)
        self._maybe_send_rating(settings, now)
        if not is_due(settings, now):
            return

        word = self._vocab_repo.get_random_word(self._user.id)
        if word is None:
            return

        # Reminders never call the AI: only an example already stored for the
        # word is shown, otherwise just the word and its translation.
        text = f"*{word.english}* — _{word.translation}_"
        if word.example:
            text += f"\n\n{word.example}"
        try:
            # The bot sends everything silently by default; reminders are the
            # one message meant to ping the user.
            self._bot.send_message(
                self._user.telegram_id, text, parse_mode="Markdown", disable_notification=False
            )
        except telebot.apihelper.ApiTelegramException as exc:
            # Most commonly "chat not found" - Telegram won't let a bot message
            # someone who hasn't started a conversation with it yet. Not fatal:
            # last_sent_at stays unset, so this is retried on the next tick.
            logger.warning("Could not send notification (has the user messaged the bot yet?): %s", exc)
            return
        self._notif_repo.mark_sent(self._user.id, now)

    def _maybe_remind_streak(self, settings: NotificationSettings, now: datetime) -> None:
        if self._motivation_repo is None:
            return
        active_days = self._motivation_repo.active_days(self._user.id)
        if not streak_reminder_due(settings, now, now.date() in active_days):
            return
        streak = compute_streak(active_days, now.date())
        try:
            self._bot.send_message(
                self._user.telegram_id, streak_reminder_text(streak.days), disable_notification=False
            )
        except telebot.apihelper.ApiTelegramException as exc:
            logger.warning("Could not send the streak reminder: %s", exc)
            return
        self._notif_repo.mark_streak_reminded(self._user.id, now.date())

    def _maybe_send_rating(self, settings: NotificationSettings, now: datetime) -> None:
        """Once a week, the results of the week that ended on Sunday (SPEC.md
        11.2); later in the week if the bot was down on Monday."""
        if self._rating_repo is None:
            return
        user, monday = self._user, week_start(now.date())
        sent_week = self._rating_repo.sent_week(user.id)
        if sent_week == monday:
            return
        if sent_week is None:  # new here: the first results come after a week of competing
            self._rating_repo.mark_sent(user.id, monday)
            return
        if now.hour < RATING_HOUR or is_quiet_hour(now.hour, settings.quiet_hours_start, settings.quiet_hours_end):
            return
        last_monday = monday - timedelta(days=7)
        scores = self._rating_repo.week_scores(last_monday)
        takes_part = any(s.user_id == user.id for s in scores)
        if takes_part and len(scores) > 1 and any(s.active for s in scores):
            try:
                self._bot.send_message(
                    user.telegram_id, rating_text(scores, last_monday, user.id, finished=True),
                    parse_mode="HTML", disable_notification=False,
                )
            except telebot.apihelper.ApiTelegramException as exc:
                logger.warning("Could not send the weekly rating: %s", exc)
                if exc.error_code not in (400, 403):  # blocked or no chat: no point in retrying
                    return
        self._rating_repo.mark_sent(user.id, monday)
