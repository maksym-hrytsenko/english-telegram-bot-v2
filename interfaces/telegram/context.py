from core.common.i18n import t
import functools
import logging
import time

import telebot
from telebot import types

import config
from core.common import current_user, i18n
from core.common.storage import users as user_store
from core.common.ai.provider import LLMProvider
from core.common.models import User
from core.common.storage.db import Database
from core.grammar.repository import GrammarRepository
from core.motivation.rating import RatingRepository
from core.motivation.repository import MotivationRepository
from core.motivation.streak import compute_streak, medals_due
from core.notifications.repository import NotificationRepository
from core.practice.repository import PracticeRepository
from core.writing.repository import WritingRepository
from core.vocab.repository import VocabRepository

logger = logging.getLogger(__name__)


class BotContext:
    """Everything the handlers share. One bot process serves every user
    (SPEC.md 4.3): `user` is whoever sent the update being handled - bound
    per update by bind_users() - and the owner outside of any update."""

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
        self.owner = user
        self.provider = provider
        self.db = db
        self.vocab_repo = vocab_repo
        self.grammar_repo = grammar_repo
        self.practice_repo = practice_repo
        self.notif_repo = notif_repo
        self.motivation_repo = motivation_repo or MotivationRepository(db)
        self.writing_repo = WritingRepository(db)
        self.rating_repo = RatingRepository(db, has_access)

    @property
    def user(self) -> User:
        return current_user.get() or self.owner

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
        user = self.user
        set_language(self.db, user.id, lang)
        user.language = lang
        if user.id == self.owner.id:
            self.owner.language = lang

    # --- levels of new words (core/vocab/levels.py) --------------------------

    @property
    def word_levels(self) -> tuple[str, ...]:
        from core.vocab import levels

        return levels.parse(self.user.word_levels)

    def set_word_levels(self, chosen) -> None:
        """Only which new words come next changes: learned words and the
        current pack are kept."""
        from core.common.storage.users import set_word_levels
        from core.vocab import levels

        value = levels.serialize(chosen)
        user = self.user
        set_word_levels(self.db, user.id, value)
        user.word_levels = value
        if user.id == self.owner.id:
            self.owner.word_levels = value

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


# --- access (SPEC.md 4.3) ---------------------------------------------------------

ACCESS_REQUEST_TEXT = (
    "🔒 Цей бот — особистий. Запит на доступ надіслано власнику; щойно він його підтвердить, "
    "я напишу.\n🔒 Этот бот — личный. Запрос на доступ отправлен владельцу; как только он его "
    "подтвердит, я напишу."
)
ACCESS_GRANTED_TEXT = "✅ Доступ відкрито! Натисни /start\n✅ Доступ открыт! Нажми /start"
_REQUEST_COOLDOWN_SECONDS = 6 * 3600
_last_request: dict[int, float] = {}
GUEST_USER_ID = -1  # bound for someone without access; owns no rows
_db: Database | None = None  # set by bind_users; access granted in the bot is stored there


def has_access(telegram_user_id: int) -> bool:
    if config.OPEN_ACCESS:
        return True
    if telegram_user_id == config.ALLOWED_TELEGRAM_USER_ID or telegram_user_id in config.ALLOWED_TELEGRAM_USER_IDS:
        return True
    return _db is not None and user_store.is_allowed(_db, telegram_user_id)


def _display_name(update) -> str:
    who = update.from_user
    name = " ".join(p for p in (who.first_name, who.last_name) if p)
    return f"{name} (@{who.username})" if who.username else name


def _request_access(bot: telebot.TeleBot, update, chat_id: int) -> None:
    """Someone without access wrote: they are told the owner was asked, and
    the owner gets the request with "allow / decline" buttons - at most once
    per few hours per person."""
    telegram_user_id = update.from_user.id
    now = time.monotonic()
    if now - _last_request.get(telegram_user_id, -_REQUEST_COOLDOWN_SECONDS) < _REQUEST_COOLDOWN_SECONDS:
        return
    _last_request[telegram_user_id] = now
    logger.info("Access request from telegram user id %s", telegram_user_id)
    bot.send_message(chat_id, ACCESS_REQUEST_TEXT)
    owner_language = None
    if _db is not None:
        owner = user_store.find_user(_db, config.ALLOWED_TELEGRAM_USER_ID)
        owner_language = owner.language if owner else None
    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton(i18n.tr("✅ Дозволити", owner_language), callback_data=f"access:allow:{telegram_user_id}"),
        types.InlineKeyboardButton(i18n.tr("❌ Відхилити", owner_language), callback_data=f"access:deny:{telegram_user_id}"),
    )
    try:
        bot.send_message(
            config.ALLOWED_TELEGRAM_USER_ID,
            i18n.tr("🔔 Запит на доступ до бота: {name}, id {id}.", owner_language).format(
                name=_display_name(update), id=telegram_user_id),
            reply_markup=markup,
        )
    except telebot.apihelper.ApiTelegramException:
        logger.exception("Could not send the access request to the owner")


def guard(bot: telebot.TeleBot, telegram_user_id: int, chat_id: int, update=None) -> bool:
    """Gate shared by every handler in every module. While
    ALLOWED_TELEGRAM_USER_ID (the owner) isn't set yet, tells whoever writes
    in their own id so it can be copied into .env; afterwards lets in the
    owner and the users with access (has_access), and turns anyone else's
    message into an access request to the owner."""
    if config.ALLOWED_TELEGRAM_USER_ID is None:
        bot.send_message(
            chat_id,
            t('Бот ще не налаштований.\nТвій Telegram user id: `{telegram_user_id}`\nВстав його в `.env` як ALLOWED_TELEGRAM_USER_ID і перезапусти бота.', telegram_user_id=telegram_user_id),
            parse_mode="Markdown",
        )
        return False
    if not has_access(telegram_user_id):
        logger.warning("Update from telegram user id %s without access", telegram_user_id)
        if update is not None and getattr(update, "from_user", None) is not None:
            _request_access(bot, update, chat_id)
        return False
    return True


def bind_users(bot: telebot.TeleBot, db: Database) -> None:
    """Makes every handler task run as the user who sent its update
    (core/common/current_user): telebot hands each update - commands,
    callbacks, next-step handlers alike - to `_exec_task`, so wrapping it
    binds the user before any handler code (or filter) runs and unbinds it
    after, in the worker thread that runs it. Users without access get no
    row and no binding (the handlers' guard turns them away)."""
    global _db
    _db = db
    original = bot._exec_task

    def bound_task(task, update):
        def run(*args, **kwargs):
            who = getattr(update, "from_user", None)
            user = None
            if who is not None:
                if config.ALLOWED_TELEGRAM_USER_ID is not None and has_access(who.id):
                    user = user_store.get_or_create_user(db, who.id, _display_name(update))
                else:
                    # never falls back to the owner: no data of anyone is reachable
                    user = User(id=GUEST_USER_ID, telegram_id=who.id)
            with current_user.acting_as(user):
                return task(*args, **kwargs)

        return run

    def exec_task(task, *args, **kwargs):
        update = args[0] if args else None
        if isinstance(update, (types.Message, types.CallbackQuery)):
            task = bound_task(task, update)
        return original(task, *args, **kwargs)

    bot._exec_task = exec_task
    _commands_cancel_text_input(bot)


def _commands_cancel_text_input(bot: telebot.TeleBot) -> None:
    """A /command sent while the bot waits for a typed answer (translation,
    sentence, new word, ...) cancels the wait and runs as a command, instead
    of being graded as the answer."""
    original = bot._notify_next_handlers

    def notify_next_handlers(new_messages):
        for message in new_messages:
            if (getattr(message, "text", None) or "").startswith("/"):
                bot.clear_step_handler_by_chat_id(message.chat.id)
        return original(new_messages)

    bot._notify_next_handlers = notify_next_handlers


def require_access(bot: telebot.TeleBot):
    """Decorator for message/callback handlers that enforces `guard` first."""

    def decorator(handler):
        @functools.wraps(handler)
        def wrapper(update, *args, **kwargs):
            user_id, chat_id = _extract_ids(update)
            if not guard(bot, user_id, chat_id, update):
                if isinstance(update, types.CallbackQuery):
                    bot.answer_callback_query(update.id)
                return None
            return handler(update, *args, **kwargs)

        return wrapper

    return decorator
