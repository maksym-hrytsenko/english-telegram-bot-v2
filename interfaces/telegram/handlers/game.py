import logging
import time

from core.common import clock
from core.common.ai.provider import AIGenerationError
from core.game import rounds
from interfaces.telegram import keyboards
from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)

# Single-user runtime state for whichever game format is currently in progress.
_active: dict[int, dict] = {}


def register(ctx: BotContext) -> None:
    bot = ctx.bot
    vocab_repo = ctx.vocab_repo
    game_repo = ctx.game_repo
    provider = ctx.provider
    guarded = require_access(bot)

    def state() -> dict:
        return _active.setdefault(ctx.user.id, {})

    @bot.message_handler(commands=["game"])
    @guarded
    def handle_game(message):
        bot.send_message(
            message.chat.id,
            "Обери формат гри:",
            reply_markup=keyboards.buttons_row(
                [("⚡ Швидкий раунд", "gm:menu:quick"), ("🔎 Вгадай слово", "gm:menu:guess")]
            ),
        )

    # --- quick round: 10 random words, multiple choice, speed bonus --------

    def _start_quick_round(chat_id: int) -> None:
        questions = rounds.build_quick_round(vocab_repo, ctx.user.id)
        if not questions:
            bot.send_message(chat_id, "У базі ще недостатньо слів для гри. Спочатку додай слова через /add.")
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
            _finish_quick_round(chat_id)

    def _finish_quick_round(chat_id: int) -> None:
        score = state()["score"]
        stats = game_repo.record_round(ctx.user.id, score, clock.now())
        bot.send_message(
            chat_id,
            f"🏁 Раунд завершено! Рахунок: {score}\n"
            f"Найкращий результат: {stats.best_score}\nЗіграно раундів: {stats.total_rounds}",
        )
        state().clear()

    # --- guess the word: AI clue -> free text guess -------------------------

    def _start_guess_word(chat_id: int) -> None:
        state().clear()
        state()["mode"] = "guess"
        state()["correct_count"] = 0
        state()["rounds_played"] = 0
        _send_guess_round(chat_id)

    def _send_guess_round(chat_id: int) -> None:
        word = rounds.pick_guess_word_target(vocab_repo, ctx.user.id)
        if word is None:
            bot.send_message(chat_id, "У базі ще недостатньо слів для гри. Спочатку додай слова через /add.")
            state().clear()
            return
        try:
            clue = provider.generate_word_clue(word.english)
        except AIGenerationError:
            bot.send_message(chat_id, "Не вдалося згенерувати підказку, спробуй ще раз за хвилину.")
            return
        state()["target_word"] = word
        sent = bot.send_message(chat_id, f"🔎 Підказка: {clue}\n\nЩо це за слово?")
        bot.register_next_step_handler(sent, _handle_guess_answer)

    @guarded
    def _handle_guess_answer(message) -> None:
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
        score = s.get("correct_count", 0)
        played = s.get("rounds_played", 0)
        stats = game_repo.record_round(ctx.user.id, score, clock.now())
        bot.send_message(
            chat_id,
            f"🏁 Гру завершено! Вгадано правильно: {score} з {played}\n"
            f"Найкращий результат: {stats.best_score}\nЗіграно раундів: {stats.total_rounds}",
        )
        state().clear()

    # --- callback routing ---------------------------------------------------

    @bot.callback_query_handler(func=lambda c: c.data.startswith("gm:"))
    @guarded
    def handle_game_callback(call) -> None:
        bot.answer_callback_query(call.id)
        parts = call.data.split(":")
        action = parts[1]
        chat_id = call.message.chat.id

        if action == "menu":
            if parts[2] == "quick":
                _start_quick_round(chat_id)
            elif parts[2] == "guess":
                _start_guess_word(chat_id)
        elif action == "qr":
            _handle_quick_answer(chat_id, int(parts[2]), int(parts[3]))
        elif action == "guess":
            if parts[2] == "again":
                _send_guess_round(chat_id)
            elif parts[2] == "stop":
                _finish_guess_word(chat_id)
