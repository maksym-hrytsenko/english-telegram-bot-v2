"""/reader: connect Lexi Reader, the reading app (SPEC.md 5.4).

Issues the user's personal key (only to READER_ALLOWED_TELEGRAM_IDS, the owner
by default) (a new one replaces the old) and tells where
to enter it; `/reader off` revokes it. Words sent from the app arrive through
interfaces/http/reader_api.py.
"""

from core.common.i18n import t
import config
from core.reader.repository import ReaderRepository
from interfaces.telegram.context import BotContext, require_access


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    repo = ReaderRepository(ctx.db)
    guarded = require_access(bot)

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
        if ctx.user.telegram_id not in config.reader_allowed_telegram_ids():
            bot.send_message(message.chat.id, t('Lexi Reader підключається лише до профілю власника бота.'))
            return
        if not config.READER_API_PORT or not config.READER_API_PUBLIC_URL:
            bot.send_message(message.chat.id, t('Зв\'язок із Lexi Reader на сервері ще не налаштовано (READER_API_PORT, READER_API_PUBLIC_URL).'))
            return
        token = repo.issue_token(ctx.user.id)
        bot.send_message(
            message.chat.id,
            t('📖 Lexi Reader: застосунок → Налаштування → «Бот для вивчення англійської».\n\nАдреса:\n{url}\n\nКлюч (особистий, не пересилай нікому):\n{token}\n\nТвій Telegram ID:\n{telegram_id}\n\nСлово з книги потрапляє сюди кнопкою «У Telegram» разом із реченням і перекладом. Якщо слово вже є в базі, нове не створюється — лише записую, що ти зустрів його в книзі. Новий /reader замінює ключ, /reader off — вимикає.', url=config.READER_API_PUBLIC_URL, token=token, telegram_id=ctx.user.telegram_id),
        )

    return {}
