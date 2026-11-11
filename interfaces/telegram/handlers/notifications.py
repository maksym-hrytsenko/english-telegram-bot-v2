from core.common.i18n import t
import logging

from telebot import types

from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)

INTERVAL_PRESETS = (1, 2, 3, 4, 6, 8, 12, 24)
HOURS_PER_ROW = 6


def _quiet_hours_text(settings) -> str:
    if settings.quiet_hours_start == settings.quiet_hours_end:
        return t('🌙 Не турбувати: вимкнено (нагадування цілодобово)')
    return (
        t('🌙 Не турбувати: з {quiet_hours_start:02d}:00 до {quiet_hours_end:02d}:00', quiet_hours_start=settings.quiet_hours_start, quiet_hours_end=settings.quiet_hours_end)
    )


def _streak_text(settings) -> str:
    if not settings.streak_reminder_enabled:
        return t('🔥 Нагадування про серію: вимкнено')
    return t('🔥 Нагадування про серію: о {streak_reminder_hour:02d}:00, якщо за день ще не було вправ', streak_reminder_hour=settings.streak_reminder_hour)


def _settings_text(settings) -> str:
    status = t('увімкнено ✅') if settings.enabled else t('вимкнено ❌')
    return (
        t('🔔 Нотифікації: {status}\n⏱ Нагадування: раз на {interval_hours} год.\n{v}\n{v2}', status=status, interval_hours=settings.interval_hours, v=_quiet_hours_text(settings), v2=_streak_text(settings))
    )


def _settings_keyboard(settings) -> types.InlineKeyboardMarkup:
    toggle_label = t('🔕 Вимкнути') if settings.enabled else t('🔔 Увімкнути')
    markup = types.InlineKeyboardMarkup()
    markup.row(types.InlineKeyboardButton(toggle_label, callback_data="n:toggle"))
    markup.row(
        types.InlineKeyboardButton(
            t('⏱ Інтервал: раз на {interval_hours} год', interval_hours=settings.interval_hours), callback_data="n:iv"
        )
    )
    markup.row(
        types.InlineKeyboardButton(
            t('🌙 Тиша з {quiet_hours_start:02d}:00', quiet_hours_start=settings.quiet_hours_start), callback_data="n:qs"
        ),
        types.InlineKeyboardButton(
            t('☀️ до {quiet_hours_end:02d}:00', quiet_hours_end=settings.quiet_hours_end), callback_data="n:qe"
        ),
    )
    streak_toggle = t('🔥 Серія: вимкнути') if settings.streak_reminder_enabled else t('🔥 Серія: увімкнути')
    markup.row(
        types.InlineKeyboardButton(streak_toggle, callback_data="n:st"),
        types.InlineKeyboardButton(t('🕖 о {streak_reminder_hour:02d}:00', streak_reminder_hour=settings.streak_reminder_hour), callback_data="n:sh"),
    )
    return markup


def _mark(label: str, selected: bool) -> str:
    return f"✅ {label}" if selected else label


def _interval_keyboard(settings) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=4)
    markup.add(
        *(
            types.InlineKeyboardButton(
                _mark(t('{h} год', h=h), h == settings.interval_hours), callback_data=f"n:iv:{h}"
            )
            for h in INTERVAL_PRESETS
        )
    )
    markup.row(types.InlineKeyboardButton(t('⬅️ Назад'), callback_data="n:back"))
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
    markup.row(types.InlineKeyboardButton(t('⬅️ Назад'), callback_data="n:back"))
    return markup


def _picker_view(kind: str, settings) -> tuple[str, types.InlineKeyboardMarkup]:
    if kind == "iv":
        return (
            t('⏱ Як часто надсилати нагадування?\nЗараз: раз на {interval_hours} год.', interval_hours=settings.interval_hours),
            _interval_keyboard(settings),
        )
    if kind == "sh":
        return (
            t('🔥 О котрій нагадувати, якщо за день ще не було жодної вправи?\nЗараз: о {streak_reminder_hour:02d}:00 (✅ — поточне значення)', streak_reminder_hour=settings.streak_reminder_hour),
            _hour_keyboard("sh", settings.streak_reminder_hour),
        )
    if kind == "qs":
        return (
            t('🌙 З якої години не турбувати?\nЗараз: з {quiet_hours_start:02d}:00 до {quiet_hours_end:02d}:00 (✅ — поточне значення)', quiet_hours_start=settings.quiet_hours_start, quiet_hours_end=settings.quiet_hours_end),
            _hour_keyboard("qs", settings.quiet_hours_start),
        )
    return (
        t('☀️ З якої години знову надсилати нагадування?\nЗараз: з {quiet_hours_start:02d}:00 до {quiet_hours_end:02d}:00 (✅ — поточне значення)', quiet_hours_start=settings.quiet_hours_start, quiet_hours_end=settings.quiet_hours_end),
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
