import logging

from interfaces.telegram import keyboards
from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)

MIN_INTERVAL_HOURS = 1
MAX_INTERVAL_HOURS = 24


def _settings_text(settings) -> str:
    status = "увімкнено ✅" if settings.enabled else "вимкнено ❌"
    return (
        f"🔔 Нотифікації: {status}\n"
        f"Інтервал: раз на {settings.interval_hours} год.\n"
        f"Тихі години: {settings.quiet_hours_start}:00–{settings.quiet_hours_end}:00"
    )


def _settings_keyboard(settings):
    toggle_label = "Вимкнути" if settings.enabled else "Увімкнути"
    return keyboards.buttons_row(
        [(toggle_label, "n:toggle"), ("−1 год", "n:dec"), ("+1 год", "n:inc")]
    )


def register(ctx: BotContext) -> None:
    bot = ctx.bot
    repo = ctx.notif_repo
    guarded = require_access(bot)

    @bot.message_handler(commands=["notify"])
    @guarded
    def handle_notify(message):
        settings = repo.get_settings(ctx.user.id)
        bot.send_message(message.chat.id, _settings_text(settings), reply_markup=_settings_keyboard(settings))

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
