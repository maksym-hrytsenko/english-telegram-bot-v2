"""/reader and "⚙️ Налаштування → 📖 Lexi Reader": connect the reading app (SPEC.md 5.4).

/reader issues the user's personal key (only to READER_ALLOWED_TELEGRAM_IDS, the
owner by default; a new one replaces the old) and tells where to enter it;
`/reader off` revokes it. The menu button first shows whether the app is
connected and issues a key only on "🔑 Отримати ключ", so a stray tap doesn't
replace a working key. Words sent from the app arrive through
interfaces/http/reader_api.py.
"""

from telebot import types

from core.common.i18n import t
import config
from core.reader.repository import ReaderRepository
from interfaces.telegram.context import BotContext, require_access

ISSUE_CALLBACK = "reader:issue"


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    repo = ReaderRepository(ctx.db)
    guarded = require_access(bot)

    def _refusal() -> str | None:
        if ctx.user.telegram_id not in config.reader_allowed_telegram_ids():
            return t('Lexi Reader підключається лише до профілю власника бота.')
        if not config.READER_API_PORT or not config.READER_API_PUBLIC_URL:
            return t('Зв\'язок із Lexi Reader на сервері ще не налаштовано (READER_API_PORT, READER_API_PUBLIC_URL).')
        return None

    def _issue_key(chat_id: int) -> None:
        refusal = _refusal()
        if refusal:
            bot.send_message(chat_id, refusal)
            return
        token = repo.issue_token(ctx.user.id)
        bot.send_message(
            chat_id,
            t('📖 Lexi Reader: застосунок → Налаштування → «Бот для вивчення англійської».\n\nАдреса:\n{url}\n\nКлюч (особистий, не пересилай нікому):\n{token}\n\nТвій Telegram ID:\n{telegram_id}\n\nСлово з книги потрапляє сюди кнопкою «У Telegram» разом із реченням і перекладом. Якщо слово вже є в базі, нове не створюється — лише записую, що ти зустрів його в книзі. Новий /reader замінює ключ, /reader off — вимикає.', url=config.READER_API_PUBLIC_URL, token=token, telegram_id=ctx.user.telegram_id),
        )

    def _show(chat_id: int) -> None:
        refusal = _refusal()
        if refusal:
            bot.send_message(chat_id, refusal)
            return
        markup = types.InlineKeyboardMarkup()
        if repo.is_connected(ctx.user.id):
            text = t('📖 Lexi Reader підключено. Слова з книг потрапляють сюди кнопкою «У Telegram» у читалці й першими йдуть у наступні пакети.\n\nНовий ключ потрібен, лише якщо читалка його не приймає: старий тоді перестане працювати.')
            markup.add(types.InlineKeyboardButton(t('🔑 Видати новий ключ'), callback_data=ISSUE_CALLBACK))
        else:
            text = t('📖 Lexi Reader — читалка книг англійською. Торкаєшся слова в книзі, натискаєш «У Telegram», і воно з реченням і перекладом додається сюди, першим у наступні пакети.\n\nЩоб підключити, отримай ключ і введи його в застосунку.')
            markup.add(types.InlineKeyboardButton(t('🔑 Отримати ключ'), callback_data=ISSUE_CALLBACK))
        bot.send_message(chat_id, text, reply_markup=markup)

    @bot.message_handler(commands=["reader"])
    @guarded
    def handle_reader(message):
        argument = (message.text or "").partition(" ")[2].strip().lower()
        if argument in ("off", "stop", "revoke"):
            if repo.revoke(ctx.user.id):
                bot.send_message(message.chat.id, t('🔌 Lexi Reader відключено: старий ключ більше не працює.'))
            else:
                bot.send_message(message.chat.id, t('Lexi Reader і так не підключено.'))
            return
        _issue_key(message.chat.id)

    @bot.callback_query_handler(func=lambda c: c.data == ISSUE_CALLBACK)
    @guarded
    def handle_issue(call):
        bot.answer_callback_query(call.id)
        _issue_key(call.message.chat.id)

    return {"reader": _show}
