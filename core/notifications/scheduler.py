import logging
import threading
from datetime import datetime

import telebot

from core.common import clock
from core.common.ai.provider import AIGenerationError, LLMProvider
from core.common.models import User
from core.notifications.repository import NotificationRepository, NotificationSettings
from core.vocab.repository import VocabRepository

logger = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 60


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


class NotificationScheduler:
    """Runs in a background daemon thread inside the same bot process (no
    separate service), checking once a minute per SPEC.md section 9."""

    def __init__(
        self,
        bot,
        user: User,
        notif_repo: NotificationRepository,
        vocab_repo: VocabRepository,
        provider: LLMProvider,
    ):
        self._bot = bot
        self._user = user
        self._notif_repo = notif_repo
        self._vocab_repo = vocab_repo
        self._provider = provider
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
        settings = self._notif_repo.get_settings(self._user.id)
        now = clock.now()
        if not is_due(settings, now):
            return

        word = self._vocab_repo.get_random_word(self._user.id)
        if word is None:
            return

        example = word.example
        if not example:
            try:
                example = self._provider.generate_example(word.english, word.translation)
                self._vocab_repo.set_example(word.id, example)
            except AIGenerationError:
                logger.warning("Could not generate example for notification word %s", word.english)
                example = ""

        text = f"*{word.english}* — _{word.translation}_"
        if example:
            text += f"\n\n{example}"
        try:
            self._bot.send_message(self._user.telegram_id, text, parse_mode="Markdown")
        except telebot.apihelper.ApiTelegramException as exc:
            # Most commonly "chat not found" - Telegram won't let a bot message
            # someone who hasn't started a conversation with it yet. Not fatal:
            # last_sent_at stays unset, so this is retried on the next tick.
            logger.warning("Could not send notification (has the user messaged the bot yet?): %s", exc)
            return
        self._notif_repo.mark_sent(self._user.id, now)
