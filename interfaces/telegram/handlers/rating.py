"""🏆 Рейтинг (/rating): who did more this week (SPEC.md 11.2). The results of
a finished week are sent by core/notifications/scheduler.py."""

from datetime import timedelta

from telebot import types

from core.common import clock
from core.common.i18n import t
from core.motivation.rating import rating_text, week_start
from interfaces.telegram.context import BotContext, require_access


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    repo = ctx.rating_repo
    guarded = require_access(bot)

    def _view(last_week: bool = False) -> tuple[str, types.InlineKeyboardMarkup]:
        markup = types.InlineKeyboardMarkup()
        if not repo.is_participant(ctx.user.id):
            markup.row(types.InlineKeyboardButton(t("🏆 Брати участь"), callback_data="rt:on"))
            return t("🙈 Ти не береш участі в рейтингу: інші не бачать твоїх результатів, підсумки тижня не надходять."), markup
        monday = week_start(clock.today()) - timedelta(days=7 if last_week else 0)
        text = rating_text(repo.week_scores(monday), monday, ctx.user.id, finished=last_week)
        markup.row(
            types.InlineKeyboardButton(t("📅 Цей тиждень"), callback_data="rt:now") if last_week
            else types.InlineKeyboardButton(t("⏮ Минулий тиждень"), callback_data="rt:last"),
            types.InlineKeyboardButton(t("🙈 Не брати участі"), callback_data="rt:off"),
        )
        return text, markup

    def _show(chat_id: int) -> None:
        text, markup = _view()
        bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=markup)

    @bot.message_handler(commands=["rating"])
    @guarded
    def handle_rating(message):
        _show(message.chat.id)

    @bot.callback_query_handler(func=lambda c: c.data.startswith("rt:"))
    @guarded
    def handle_rating_callback(call):
        bot.answer_callback_query(call.id)
        action = call.data.split(":", 1)[1]
        if action in ("on", "off"):
            if repo.is_participant(ctx.user.id) == (action == "on"):
                return  # a second tap: nothing to change
            repo.set_participant(ctx.user.id, action == "on")
        text, markup = _view(last_week=action == "last")
        bot.edit_message_text(text, chat_id=call.message.chat.id, message_id=call.message.message_id,
                              parse_mode="HTML", reply_markup=markup)

    return {"rating": _show}
