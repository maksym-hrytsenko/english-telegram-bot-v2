import logging
import time

from core.common import clock
from core.common.ai.provider import AIGenerationError
from core.game import rounds
from interfaces.telegram import keyboards, menu
from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)

# Single-user runtime state for whichever practice format is currently in progress.
_active: dict[int, dict] = {}


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    vocab_repo = ctx.vocab_repo
    game_repo = ctx.game_repo
    provider = ctx.provider
    guarded = require_access(bot)

    def state() -> dict:
        return _active.setdefault(ctx.user.id, {})

    @bot.message_handler(commands=["practice", "game"])
    @guarded
    def handle_practice(message):
        _show_format_menu(message.chat.id)

    def _show_format_menu(chat_id: int) -> None:
        bot.send_message(
            chat_id,
            "Обери формат тренування:",
            reply_markup=keyboards.buttons_row(
                [
                    ("🔤 Оберіть переклад", "gm:menu:quick"),
                    ("🔎 Вгадай слово", "gm:menu:guess"),
                ]
            ),
        )
        bot.send_message(
            chat_id,
            " ",
            reply_markup=keyboards.buttons_row(
                [
                    ("✏️ Встав слово", "gm:menu:fillblank"),
                    ("✅❌ Правильна пара?", "gm:menu:truefalse"),
                ]
            ),
        )

    # --- format 1: choose the translation, 10 random words, speed bonus ----

    def _start_quick_round(chat_id: int) -> None:
        questions = rounds.build_quick_round(vocab_repo, ctx.user.id)
        if not questions:
            bot.send_message(chat_id, "У базі ще недостатньо слів. Спочатку додай слова через /add.")
            return
        state().clear()
        state()["mode"] = "quick"
        state()["questions"] = questions
        state()["score"] = 0
        _send_quick_question(chat_id, 0)

    def _send_quick_question(chat_id: int, index: int) -> None:
        questions = state()["questions"]
        word = questions[index].word
        text = f"{keyboards.progress_bar(index + 1, len(questions))}\n\nЯкий переклад слова *{word.english}*?"
        state()["asked_at"] = time.monotonic()
        bot.send_message(
            chat_id,
            text,
            parse_mode="Markdown",
            reply_markup=keyboards.options_keyboard("gm:qr", index, questions[index].options),
        )

    def _handle_quick_answer(chat_id: int, index: int, choice: int) -> None:
        s = state()
        question = s["questions"][index]
        elapsed = time.monotonic() - s.get("asked_at", time.monotonic())
        correct = choice == question.correct_index
        points = rounds.score_answer(correct, elapsed)
        s["score"] += points
        if correct:
            feedback = f"✅ +{points}"
        else:
            feedback = f"❌ Правильно: {question.options[question.correct_index]}"
        bot.send_message(chat_id, feedback)
        if index + 1 < len(s["questions"]):
            _send_quick_question(chat_id, index + 1)
        else:
            _finish_round(chat_id, s["score"], len(s["questions"]))

    # --- format 2: AI clue -> guess the English word ------------------------

    def _start_guess_word(chat_id: int) -> None:
        state().clear()
        state()["mode"] = "guess"
        state()["correct_count"] = 0
        state()["rounds_played"] = 0
        _send_guess_round(chat_id)

    def _send_guess_round(chat_id: int) -> None:
        word = rounds.pick_guess_word_target(vocab_repo, ctx.user.id)
        if word is None:
            bot.send_message(chat_id, "У базі ще недостатньо слів. Спочатку додай слова через /add.")
            state().clear()
            return
        try:
            clue = provider.generate_word_clue(word.english)
        except AIGenerationError:
            bot.send_message(chat_id, "Не вдалося згенерувати підказку, спробуй ще раз за хвилину.")
            return
        state()["target_word"] = word
        sent = bot.send_message(chat_id, f"🔎 Підказка: {clue}\n\nЩо це за слово?" + menu.MENU_HINT)
        bot.register_next_step_handler(sent, _handle_guess_answer)

    @guarded
    def _handle_guess_answer(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            state().clear()
            menu.dispatch(nav, message.chat.id)
            return
        s = state()
        word = s.get("target_word")
        if word is None:
            return
        s["rounds_played"] = s.get("rounds_played", 0) + 1
        correct = rounds.check_guess(message.text, word)
        if correct:
            s["correct_count"] = s.get("correct_count", 0) + 1
            text = "✅ Правильно!"
        else:
            text = f"❌ Правильна відповідь: {word.english}"
        bot.send_message(message.chat.id, text)
        bot.send_message(
            message.chat.id,
            "Що далі?",
            reply_markup=keyboards.buttons_row([("Ще", "gm:guess:again"), ("Завершити", "gm:guess:stop")]),
        )

    def _finish_guess_word(chat_id: int) -> None:
        s = state()
        _finish_round(chat_id, s.get("correct_count", 0), s.get("rounds_played", 0))

    # --- format 3: AI sentence with a blank -> type the missing word -------

    def _start_fill_blank(chat_id: int) -> None:
        state().clear()
        state()["mode"] = "fillblank"
        state()["correct_count"] = 0
        state()["rounds_played"] = 0
        _send_fill_blank_round(chat_id)

    def _send_fill_blank_round(chat_id: int) -> None:
        word = rounds.pick_guess_word_target(vocab_repo, ctx.user.id)
        if word is None:
            bot.send_message(chat_id, "У базі ще недостатньо слів. Спочатку додай слова через /add.")
            state().clear()
            return
        try:
            sentence = provider.generate_fill_blank_sentence(word.english)
        except AIGenerationError:
            bot.send_message(chat_id, "Не вдалося згенерувати речення, спробуй ще раз за хвилину.")
            return
        state()["target_word"] = word
        sent = bot.send_message(chat_id, f"✏️ {sentence}\n\nЯке слово пропущено?" + menu.MENU_HINT)
        bot.register_next_step_handler(sent, _handle_fill_blank_answer)

    @guarded
    def _handle_fill_blank_answer(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            state().clear()
            menu.dispatch(nav, message.chat.id)
            return
        s = state()
        word = s.get("target_word")
        if word is None:
            return
        s["rounds_played"] = s.get("rounds_played", 0) + 1
        correct = rounds.check_guess(message.text, word)
        if correct:
            s["correct_count"] = s.get("correct_count", 0) + 1
            text = "✅ Правильно!"
        else:
            text = f"❌ Правильне слово: {word.english}"
        bot.send_message(message.chat.id, text)
        bot.send_message(
            message.chat.id,
            "Що далі?",
            reply_markup=keyboards.buttons_row([("Ще", "gm:fb:again"), ("Завершити", "gm:fb:stop")]),
        )

    def _finish_fill_blank(chat_id: int) -> None:
        s = state()
        _finish_round(chat_id, s.get("correct_count", 0), s.get("rounds_played", 0))

    # --- format 4: word + translation, is the pairing correct? -------------

    def _start_true_false(chat_id: int) -> None:
        pairs = rounds.build_true_false_round(vocab_repo, ctx.user.id)
        if not pairs:
            bot.send_message(chat_id, "У базі ще недостатньо слів. Спочатку додай слова через /add.")
            return
        state().clear()
        state()["mode"] = "truefalse"
        state()["pairs"] = pairs
        state()["score"] = 0
        _send_true_false_question(chat_id, 0)

    def _send_true_false_question(chat_id: int, index: int) -> None:
        pairs = state()["pairs"]
        pair = pairs[index]
        text = (
            f"{keyboards.progress_bar(index + 1, len(pairs))}\n\n"
            f"*{pair.word.english}* — _{pair.shown_translation}_\n\nЦе правильна пара?"
        )
        bot.send_message(
            chat_id,
            text,
            parse_mode="Markdown",
            reply_markup=keyboards.buttons_row([("✅ Так", f"gm:tf:{index}:1"), ("❌ Ні", f"gm:tf:{index}:0")]),
        )

    def _handle_true_false_answer(chat_id: int, index: int, answered_yes: bool) -> None:
        s = state()
        pair = s["pairs"][index]
        correct = answered_yes == pair.is_correct
        if correct:
            s["score"] += 1
            feedback = "✅ Правильно!"
        else:
            real = "так, це правильна пара" if pair.is_correct else "ні, невірна пара"
            feedback = f"❌ Насправді {real}. *{pair.word.english}* — _{pair.word.translation}_"
        bot.send_message(chat_id, feedback, parse_mode="Markdown")
        if index + 1 < len(s["pairs"]):
            _send_true_false_question(chat_id, index + 1)
        else:
            _finish_round(chat_id, s["score"], len(s["pairs"]))

    # --- shared wrap-up -------------------------------------------------

    def _finish_round(chat_id: int, score: int, played: int) -> None:
        stats = game_repo.record_round(ctx.user.id, score, clock.now())
        bot.send_message(
            chat_id,
            f"🏁 Тренування завершено! Результат: {score} з {played}\n"
            f"Найкращий результат: {stats.best_score}\nЗіграно раундів: {stats.total_rounds}",
        )
        state().clear()

    # --- callback routing ----------------------------------------------

    @bot.callback_query_handler(func=lambda c: c.data.startswith("gm:"))
    @guarded
    def handle_practice_callback(call) -> None:
        bot.answer_callback_query(call.id)
        parts = call.data.split(":")
        action = parts[1]
        chat_id = call.message.chat.id

        if action == "menu":
            fmt = parts[2]
            if fmt == "quick":
                _start_quick_round(chat_id)
            elif fmt == "guess":
                _start_guess_word(chat_id)
            elif fmt == "fillblank":
                _start_fill_blank(chat_id)
            elif fmt == "truefalse":
                _start_true_false(chat_id)
        elif action == "qr":
            _handle_quick_answer(chat_id, int(parts[2]), int(parts[3]))
        elif action == "guess":
            if parts[2] == "again":
                _send_guess_round(chat_id)
            elif parts[2] == "stop":
                _finish_guess_word(chat_id)
        elif action == "fb":
            if parts[2] == "again":
                _send_fill_blank_round(chat_id)
            elif parts[2] == "stop":
                _finish_fill_blank(chat_id)
        elif action == "tf":
            _handle_true_false_answer(chat_id, int(parts[2]), bool(int(parts[3])))

    return {"practice": _show_format_menu}
