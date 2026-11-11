from core.common.i18n import t
import functools
import logging

import telebot
from telebot import types

import config
from core.common import i18n
from core.common.ai.provider import LLMProvider
from core.common.models import User
from core.common.storage.db import Database
from core.grammar.repository import GrammarRepository
from core.motivation.repository import MotivationRepository
from core.motivation.streak import compute_streak, medals_due
from core.notifications.repository import NotificationRepository
from core.practice.repository import PracticeRepository
from core.writing.repository import WritingRepository
from core.vocab.repository import VocabRepository

logger = logging.getLogger(__name__)


class BotContext:
    def __init__(
        self,
        bot: telebot.TeleBot,
        user: User,
        provider: LLMProvider,
        db: Database,
        vocab_repo: VocabRepository,
        grammar_repo: GrammarRepository,
        practice_repo: PracticeRepository,
        notif_repo: NotificationRepository,
        motivation_repo: MotivationRepository | None = None,
    ):
        self.bot = bot
        self.user = user
        self.provider = provider
        self.db = db
        self.vocab_repo = vocab_repo
        self.grammar_repo = grammar_repo
        self.practice_repo = practice_repo
        self.notif_repo = notif_repo
        self.motivation_repo = motivation_repo or MotivationRepository(db)
        self.writing_repo = WritingRepository(db)
        self._apply_language()

    # --- language (SPEC.md 5.1) ---------------------------------------------

    @property
    def lang(self) -> str:
        """The language the user learns English from (default until chosen)."""
        return i18n.normalize(self.user.language)

    def t(self, text: str, /, **values) -> str:
        """A bot text (written in Ukrainian in the code) in the user's
        language; `values` fill its {placeholders}."""
        translated = i18n.tr(text, self.lang)
        return translated.format(**values) if values else translated

    def set_language(self, lang: str) -> None:
        """Only the language of texts changes: progress (learned words, SRS,
        packs, grammar units, streak) is language-independent and kept."""
        from core.common.storage.users import set_language

        lang = i18n.normalize(lang)
        set_language(self.db, self.user.id, lang)
        self.user.language = lang
        self._apply_language()

    def _apply_language(self) -> None:
        """Repositories hand out content (translations, grammar, practice
        tasks) in the user's language."""
        for repo in (self.vocab_repo, self.grammar_repo, self.practice_repo):
            repo.lang = self.lang

    def record_activity(self, chat_id: int) -> None:
        """Call on every answered task (any mode). The first answer of a day
        extends the streak; a streak milestone reached by it is congratulated
        right away. Never lets a problem here break the answer itself."""
        try:
            if not self.motivation_repo.record_activity(self.user.id):
                return
            streak = compute_streak(self.motivation_repo.active_days(self.user.id), _today())
            already = set(self.motivation_repo.awarded(self.user.id))
            for medal in medals_due(streak.days, already):
                if self.motivation_repo.award(self.user.id, medal.code):
                    self.bot.send_message(
                        chat_id,
                        t('🏅 Нова медаль: {emoji} «{title}»!\nТи займаєшся {days} дн. поспіль 🔥 Так тримати!', emoji=medal.emoji, title=t(medal.title), days=streak.days),
                    )
        except Exception:
            logger.exception("Could not record activity")


def _today():
    from core.common import clock

    return clock.today()


def _extract_ids(update: types.Message | types.CallbackQuery) -> tuple[int, int]:
    if isinstance(update, types.CallbackQuery):
        return update.from_user.id, update.message.chat.id
    return update.from_user.id, update.chat.id


def guard(bot: telebot.TeleBot, telegram_user_id: int, chat_id: int) -> bool:
    """Gate shared by every handler in every module. While
    ALLOWED_TELEGRAM_USER_ID isn't set yet, tells whoever writes in their own
    id so it can be copied into .env; afterwards silently ignores anyone else."""
    if config.ALLOWED_TELEGRAM_USER_ID is None:
        bot.send_message(
            chat_id,
            t('Бот ще не налаштований.\nТвій Telegram user id: `{telegram_user_id}`\nВстав його в `.env` як ALLOWED_TELEGRAM_USER_ID і перезапусти бота.', telegram_user_id=telegram_user_id),
            parse_mode="Markdown",
        )
        return False
    if telegram_user_id != config.ALLOWED_TELEGRAM_USER_ID:
        logger.warning("Ignoring update from unauthorized telegram user id %s", telegram_user_id)
        return False
    return True


def require_access(bot: telebot.TeleBot):
    """Decorator for message/callback handlers that enforces `guard` first."""

    def decorator(handler):
        @functools.wraps(handler)
        def wrapper(update, *args, **kwargs):
            user_id, chat_id = _extract_ids(update)
            if not guard(bot, user_id, chat_id):
                if isinstance(update, types.CallbackQuery):
                    bot.answer_callback_query(update.id)
                return None
            return handler(update, *args, **kwargs)

        return wrapper

    return decorator
