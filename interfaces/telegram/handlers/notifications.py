import logging

from telebot import types

from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)

MIN_INTERVAL_HOURS = 1
MAX_INTERVAL_HOURS = 24


def _settings_text(settings) -> str:
    status = "увімкнено ✅" if settings.enabled else "вимкнено ❌"
    return (
        f"🔔 Нотифікації: {status}\n"
        f"Інтервал: раз на {settings.interval_hours} год.\n"
        f"Тихі години (нотифікації не приходять): {settings.quiet_hours_start:02d}:00–"
        f"{settings.quiet_hours_end:02d}:00"
    )


def _settings_keyboard(settings) -> types.InlineKeyboardMarkup:
    toggle_label = "Вимкнути" if settings.enabled else "Увімкнути"
    markup = types.InlineKeyboardMarkup()
    markup.row(types.InlineKeyboardButton(toggle_label, callback_data="n:toggle"))
    markup.row(
        types.InlineKeyboardButton("Інтервал −1 год", callback_data="n:dec"),
        types.InlineKeyboardButton("Інтервал +1 год", callback_data="n:inc"),
    )
    markup.row(
        types.InlineKeyboardButton("Тихі з −1 год", callback_data="n:qs_dec"),
        types.InlineKeyboardButton("Тихі з +1 год", callback_data="n:qs_inc"),
    )
    markup.row(
        types.InlineKeyboardButton("Тихі до −1 год", callback_data="n:qe_dec"),
        types.InlineKeyboardButton("Тихі до +1 год", callback_data="n:qe_inc"),
    )
    return markup


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    repo = ctx.notif_repo
    guarded = require_access(bot)

    @bot.message_handler(commands=["notify"])
    @guarded
    def handle_notify(message):
        _show_settings(message.chat.id)

    def _show_settings(chat_id: int) -> None:
        settings = repo.get_settings(ctx.user.id)
        bot.send_message(chat_id, _settings_text(settings), reply_markup=_settings_keyboard(settings))

    @bot.callback_query_handler(func=lambda c: c.data.startswith("n:"))
    @guarded
    def handle_notify_callback(call) -> None:
        action = call.data.split(":")[1]
        current = repo.get_settings(ctx.user.id)

        if action == "toggle":
            settings = repo.set_enabled(ctx.user.id, not current.enabled)
        elif action == "inc":
            if current.interval_hours >= MAX_INTERVAL_HOURS:
                bot.answer_callback_query(call.id, "Вже максимум (24 год)")
                return
            settings = repo.set_interval(ctx.user.id, current.interval_hours + 1)
        elif action == "dec":
            if current.interval_hours <= MIN_INTERVAL_HOURS:
                bot.answer_callback_query(call.id, "Вже мінімум (1 год)")
                return
            settings = repo.set_interval(ctx.user.id, current.interval_hours - 1)
        elif action == "qs_inc":
            settings = repo.set_quiet_hours(
                ctx.user.id, (current.quiet_hours_start + 1) % 24, current.quiet_hours_end
            )
        elif action == "qs_dec":
            settings = repo.set_quiet_hours(
                ctx.user.id, (current.quiet_hours_start - 1) % 24, current.quiet_hours_end
            )
        elif action == "qe_inc":
            settings = repo.set_quiet_hours(
                ctx.user.id, current.quiet_hours_start, (current.quiet_hours_end + 1) % 24
            )
        elif action == "qe_dec":
            settings = repo.set_quiet_hours(
                ctx.user.id, current.quiet_hours_start, (current.quiet_hours_end - 1) % 24
            )
        else:
            bot.answer_callback_query(call.id)
            return

        bot.answer_callback_query(call.id)
        bot.edit_message_text(
            _settings_text(settings),
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=_settings_keyboard(settings),
        )

    return {"notify": _show_settings}
