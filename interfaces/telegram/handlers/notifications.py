import logging

from telebot import types

from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)

INTERVAL_PRESETS = (1, 2, 3, 4, 6, 8, 12, 24)
HOURS_PER_ROW = 6


def _quiet_hours_text(settings) -> str:
    if settings.quiet_hours_start == settings.quiet_hours_end:
        return "🌙 Не турбувати: вимкнено (нагадування цілодобово)"
    return (
        f"🌙 Не турбувати: з {settings.quiet_hours_start:02d}:00 "
        f"до {settings.quiet_hours_end:02d}:00"
    )


def _streak_text(settings) -> str:
    if not settings.streak_reminder_enabled:
        return "🔥 Нагадування про серію: вимкнено"
    return f"🔥 Нагадування про серію: о {settings.streak_reminder_hour:02d}:00, якщо за день ще не було вправ"


def _settings_text(settings) -> str:
    status = "увімкнено ✅" if settings.enabled else "вимкнено ❌"
    return (
        f"🔔 Нотифікації: {status}\n"
        f"⏱ Нагадування: раз на {settings.interval_hours} год.\n"
        f"{_quiet_hours_text(settings)}\n"
        f"{_streak_text(settings)}"
    )


def _settings_keyboard(settings) -> types.InlineKeyboardMarkup:
    toggle_label = "🔕 Вимкнути" if settings.enabled else "🔔 Увімкнути"
    markup = types.InlineKeyboardMarkup()
    markup.row(types.InlineKeyboardButton(toggle_label, callback_data="n:toggle"))
    markup.row(
        types.InlineKeyboardButton(
            f"⏱ Інтервал: раз на {settings.interval_hours} год", callback_data="n:iv"
        )
    )
    markup.row(
        types.InlineKeyboardButton(
            f"🌙 Тиша з {settings.quiet_hours_start:02d}:00", callback_data="n:qs"
        ),
        types.InlineKeyboardButton(
            f"☀️ до {settings.quiet_hours_end:02d}:00", callback_data="n:qe"
        ),
    )
    streak_toggle = "🔥 Серія: вимкнути" if settings.streak_reminder_enabled else "🔥 Серія: увімкнути"
    markup.row(
        types.InlineKeyboardButton(streak_toggle, callback_data="n:st"),
        types.InlineKeyboardButton(f"🕖 о {settings.streak_reminder_hour:02d}:00", callback_data="n:sh"),
    )
    return markup


def _mark(label: str, selected: bool) -> str:
    return f"✅ {label}" if selected else label


def _interval_keyboard(settings) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=4)
    markup.add(
        *(
            types.InlineKeyboardButton(
                _mark(f"{h} год", h == settings.interval_hours), callback_data=f"n:iv:{h}"
            )
            for h in INTERVAL_PRESETS
        )
    )
    markup.row(types.InlineKeyboardButton("⬅️ Назад", callback_data="n:back"))
    return markup


def _hour_keyboard(prefix: str, current: int) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=HOURS_PER_ROW)
    markup.add(
        *(
            types.InlineKeyboardButton(
                "✅" if h == current else f"{h:02d}", callback_data=f"n:{prefix}:{h}"
            )
            for h in range(24)
        )
    )
    markup.row(types.InlineKeyboardButton("⬅️ Назад", callback_data="n:back"))
    return markup


def _picker_view(kind: str, settings) -> tuple[str, types.InlineKeyboardMarkup]:
    if kind == "iv":
        return (
            f"⏱ Як часто надсилати нагадування?\nЗараз: раз на {settings.interval_hours} год.",
            _interval_keyboard(settings),
        )
    if kind == "sh":
        return (
            "🔥 О котрій нагадувати, якщо за день ще не було жодної вправи?\n"
            f"Зараз: о {settings.streak_reminder_hour:02d}:00 (✅ — поточне значення)",
            _hour_keyboard("sh", settings.streak_reminder_hour),
        )
    if kind == "qs":
        return (
            "🌙 З якої години не турбувати?\n"
            f"Зараз: з {settings.quiet_hours_start:02d}:00 "
            f"до {settings.quiet_hours_end:02d}:00 (✅ — поточне значення)",
            _hour_keyboard("qs", settings.quiet_hours_start),
        )
    return (
        "☀️ З якої години знову надсилати нагадування?\n"
        f"Зараз: з {settings.quiet_hours_start:02d}:00 "
        f"до {settings.quiet_hours_end:02d}:00 (✅ — поточне значення)",
        _hour_keyboard("qe", settings.quiet_hours_end),
    )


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

    def _edit(call, text: str, markup: types.InlineKeyboardMarkup) -> None:
        bot.edit_message_text(
            text,
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=markup,
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("n:"))
    @guarded
    def handle_notify_callback(call) -> None:
        parts = call.data.split(":")
        action = parts[1]
        value = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
        current = repo.get_settings(ctx.user.id)

        if action == "toggle":
            settings = repo.set_enabled(ctx.user.id, not current.enabled)
        elif action == "back":
            settings = current
        elif action == "st":
            settings = repo.set_streak_reminder(ctx.user.id, not current.streak_reminder_enabled)
        elif action in ("iv", "qs", "qe", "sh") and value is None:
            bot.answer_callback_query(call.id)
            _edit(call, *_picker_view(action, current))
            return
        elif action == "iv" and value in INTERVAL_PRESETS:
            settings = repo.set_interval(ctx.user.id, value)
        elif action == "qs" and 0 <= value < 24:
            settings = repo.set_quiet_hours(ctx.user.id, value, current.quiet_hours_end)
        elif action == "sh" and 0 <= value < 24:
            settings = repo.set_streak_reminder_hour(ctx.user.id, value)
        elif action == "qe" and 0 <= value < 24:
            settings = repo.set_quiet_hours(ctx.user.id, current.quiet_hours_start, value)
        else:
            bot.answer_callback_query(call.id)
            return

        bot.answer_callback_query(call.id)
        _edit(call, _settings_text(settings), _settings_keyboard(settings))

    return {"notify": _show_settings}
