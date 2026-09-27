import functools
import logging

import telebot
from telebot import types

import config
from core.common.ai.provider import LLMProvider
from core.common.models import User
from core.common.storage.db import Database
from core.grammar.repository import GrammarRepository
from core.notifications.repository import NotificationRepository
from core.practice.repository import PracticeRepository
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
    ):
        self.bot = bot
        self.user = user
        self.provider = provider
        self.db = db
        self.vocab_repo = vocab_repo
        self.grammar_repo = grammar_repo
        self.practice_repo = practice_repo
        self.notif_repo = notif_repo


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
            "Бот ще не налаштований.\n"
            f"Твій Telegram user id: `{telegram_user_id}`\n"
            "Встав його в `.env` як ALLOWED_TELEGRAM_USER_ID і перезапусти бота.",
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
