import logging
import random

from core.common import clock
from core.common.ai.provider import AIGenerationError
from core.grammar import exercises as grammar_exercises
from core.grammar.models import EXERCISE_FILL_BLANK, EXERCISE_TYPES, STATUS_MASTERED
from interfaces.telegram import keyboards, menu
from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)

# Single-user runtime state: which topic/exercise is currently open.
_active: dict[int, dict] = {}


def _topic_text(topic) -> str:
    text = f"📖 *{topic.title}*\n\n{topic.rule_text}"
    if topic.examples:
        text += f"\n\n*Приклади:*\n{topic.examples}"
    return text


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    repo = ctx.grammar_repo
    provider = ctx.provider
    guarded = require_access(bot)

    def state() -> dict:
        return _active.setdefault(ctx.user.id, {})

    @bot.message_handler(commands=["grammar"])
    @guarded
    def handle_grammar(message):
        _show_topic(message.chat.id)

    def _show_topic(chat_id: int) -> None:
        topic = repo.get_current_topic()
        if topic is None:
            bot.send_message(chat_id, "Усі теми граматики пройдено! 🎉")
            return
        if not topic.rule_text:
            try:
                explanation = provider.explain_grammar_rule(topic.title)
            except AIGenerationError:
                bot.send_message(chat_id, "Не вдалося згенерувати пояснення, спробуй ще раз за хвилину.")
                return
            repo.set_rule_cache(topic.id, explanation.rule_text, explanation.examples)
            topic.rule_text = explanation.rule_text
            topic.examples = explanation.examples
        state()["topic_id"] = topic.id
        bot.send_message(
            chat_id,
            _topic_text(topic),
            parse_mode="Markdown",
            reply_markup=keyboards.single_button("Практикувати ✏️", f"g:practice:{topic.id}"),
        )

    def _start_exercise(chat_id: int, topic_id: int) -> None:
        topic = repo.get_topic(topic_id)
        if topic is None:
            return
        exercise_type = random.choice(EXERCISE_TYPES)
        try:
            exercise = provider.generate_grammar_exercise(topic.title, exercise_type)
        except AIGenerationError:
            bot.send_message(chat_id, "Не вдалося згенерувати вправу, спробуй ще раз за хвилину.")
            return
        state()["topic_id"] = topic_id
        state()["exercise"] = exercise
        if exercise.exercise_type == "multiple_choice" and exercise.options:
            bot.send_message(
                chat_id, exercise.prompt, reply_markup=keyboards.options_keyboard("g:mc", 0, exercise.options)
            )
        else:
            sent = bot.send_message(chat_id, exercise.prompt + menu.MENU_HINT)
            bot.register_next_step_handler(sent, _handle_text_answer)

    def _after_answer(chat_id: int, feedback, exercise_type: str) -> None:
        topic_id = state()["topic_id"]
        updated_topic = repo.record_attempt(topic_id, exercise_type, feedback.correct, clock.now())
        icon = "✅" if feedback.correct else "❌"
        text = f"{icon} {feedback.message}"
        if feedback.correct and updated_topic.status == STATUS_MASTERED:
            text += "\n\n🎉 Тему опановано!"
        bot.send_message(chat_id, text)
        bot.send_message(
            chat_id,
            "Що далі?",
            reply_markup=keyboards.buttons_row(
                [("Ще вправу", f"g:practice:{topic_id}"), ("До теми", "g:show")]
            ),
        )

    @guarded
    def _handle_text_answer(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            _active.pop(ctx.user.id, None)
            menu.dispatch(nav, message.chat.id)
            return
        exercise = state().get("exercise")
        if exercise is None:
            return
        if exercise.exercise_type == EXERCISE_FILL_BLANK:
            feedback = grammar_exercises.check_fill_blank(exercise, message.text)
        else:
            try:
                feedback = provider.check_grammar_answer(exercise, message.text)
            except AIGenerationError:
                bot.send_message(message.chat.id, "Не вдалося перевірити, спробуй ще раз за хвилину.")
                sent = bot.send_message(message.chat.id, "Спробуй відповісти ще раз:" + menu.MENU_HINT)
                bot.register_next_step_handler(sent, _handle_text_answer)
                return
        _after_answer(message.chat.id, feedback, exercise.exercise_type)

    @bot.callback_query_handler(func=lambda c: c.data.startswith("g:"))
    @guarded
    def handle_grammar_callback(call) -> None:
        bot.answer_callback_query(call.id)
        parts = call.data.split(":")
        action = parts[1]
        chat_id = call.message.chat.id

        if action == "practice":
            _start_exercise(chat_id, int(parts[2]))
        elif action == "show":
            _show_topic(chat_id)
        elif action == "mc":
            exercise = state().get("exercise")
            if exercise is None:
                return
            feedback = grammar_exercises.check_multiple_choice(exercise, int(parts[3]))
            _after_answer(chat_id, feedback, exercise.exercise_type)

    return {"grammar": _show_topic}
