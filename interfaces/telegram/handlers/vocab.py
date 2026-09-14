import io
import logging

from core.common import clock, tts
from core.common.ai.provider import AIGenerationError
from core.vocab import exercises
from core.vocab import session as vocab_session
from core.vocab.models import (
    EXERCISE_MULTIPLE_CHOICE,
    EXERCISE_SENTENCE,
    EXERCISE_WRITE,
    STAGE_FLASHCARDS,
    STAGE_MULTIPLE_CHOICE,
    STAGE_READING,
    STAGE_SENTENCES,
    STAGE_WRITE,
    STAGE_ORDER,
)
from interfaces.telegram import keyboards, menu
from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)


def _word_list_text(new_words, review_words) -> str:
    lines = [f"📚 *Сьогодні:* {len(new_words)} нових + {len(review_words)} на повторення\n"]
    if new_words:
        lines.append("*Нові:*")
        lines.extend(f"• {w.english}" for w in new_words)
    if review_words:
        lines.append("\n*На повторення:*")
        lines.extend(f"• {w.english}" for w in review_words)
    return "\n".join(lines)


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    repo = ctx.vocab_repo
    provider = ctx.provider
    guarded = require_access(bot)

    def rt() -> dict:
        return vocab_session.get_runtime(ctx.user.id)

    # ------------------------------------------------------------------
    # /today entrypoint
    # ------------------------------------------------------------------

    @bot.message_handler(commands=["today"])
    @guarded
    def handle_today(message):
        _show_today(message.chat.id)

    def _show_today(chat_id: int) -> None:
        session = vocab_session.get_or_create_today_session(repo, ctx.user.id)
        if session.completed_at is not None:
            bot.send_message(
                chat_id,
                "Сьогоднішню сесію вже пройдено ✅\nХочеш вільно повторити ці слова "
                "(без впливу на прогрес)?",
                reply_markup=keyboards.single_button("Повторити", "v:repeat"),
            )
            return

        state = rt()
        state.clear()
        state["session"] = session
        state["words"] = repo.get_words_by_ids(session.all_word_ids)
        state["results"] = {}
        state["practice_mode"] = False
        state["mc_options"] = {}

        new_words = repo.get_words_by_ids(session.new_word_ids)
        review_words = repo.get_words_by_ids(session.review_word_ids)
        bot.send_message(chat_id, _word_list_text(new_words, review_words), parse_mode="Markdown")
        _start_stage(chat_id, session.stage)

    @bot.message_handler(commands=["add"])
    @guarded
    def handle_add(message):
        _start_add_prompt(message.chat.id)

    def _start_add_prompt(chat_id: int) -> None:
        sent = bot.send_message(chat_id, "Яке слово чи фразу хочеш додати?" + menu.MENU_HINT)
        bot.register_next_step_handler(sent, _handle_add_word)

    @guarded
    def _handle_add_word(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            menu.dispatch(nav, message.chat.id)
            return
        english = message.text.strip()
        if not english:
            bot.send_message(message.chat.id, "Порожній ввід. Спробуй /add ще раз.")
            return
        if repo.word_exists(ctx.user.id, english):
            bot.send_message(message.chat.id, f"«{english}» вже є у твоєму списку слів.")
            return
        try:
            translation = provider.translate(english)
            example = provider.generate_example(english, translation)
        except AIGenerationError:
            bot.send_message(message.chat.id, "Не вдалося згенерувати, спробуй ще раз за хвилину.")
            return
        word = repo.add_word(ctx.user.id, english, translation, example)
        bot.send_message(
            message.chat.id,
            f"Додано ✅\n*{word.english}* — _{word.translation}_\n{word.example}",
            parse_mode="Markdown",
            reply_markup=keyboards.single_button("🔊 Озвучити", f"v:say:{word.id}"),
        )

    # ------------------------------------------------------------------
    # stage dispatch
    # ------------------------------------------------------------------

    def _start_stage(chat_id: int, stage: str) -> None:
        rt()["index"] = 0
        if stage == STAGE_FLASHCARDS:
            _send_flashcard(chat_id, 0)
        elif stage == STAGE_MULTIPLE_CHOICE:
            _send_mc_question(chat_id, 0)
        elif stage == STAGE_WRITE:
            _ask_write(chat_id, 0)
        elif stage == STAGE_SENTENCES:
            rt()["groups"] = exercises.group_words_for_sentences(rt()["words"])
            _ask_sentence(chat_id, 0)
        elif stage == STAGE_READING:
            _send_reading(chat_id)

    def _advance_stage(chat_id: int) -> None:
        state = rt()
        session = state["session"]
        next_stage = STAGE_ORDER[STAGE_ORDER.index(session.stage) + 1]
        session.stage = next_stage
        if not state.get("practice_mode"):
            repo.update_stage(session.id, next_stage)
        _start_stage(chat_id, next_stage)

    def _start_practice_repeat(chat_id: int) -> None:
        session = repo.get_session_by_date(ctx.user.id, clock.today())
        if session is None:
            return
        state = rt()
        state.clear()
        state["session"] = session
        state["words"] = repo.get_words_by_ids(session.all_word_ids)
        state["results"] = {}
        state["practice_mode"] = True
        state["mc_options"] = {}
        bot.send_message(chat_id, "Вільне повторення (не впливає на прогрес):")
        _start_stage(chat_id, STAGE_FLASHCARDS)

    # ------------------------------------------------------------------
    # flashcards
    # ------------------------------------------------------------------

    def _send_flashcard(chat_id: int, index: int) -> None:
        words = rt()["words"]
        word = words[index]
        text = f"{keyboards.progress_bar(index + 1, len(words))}\n\n*{word.english}*"
        bot.send_message(
            chat_id, text, parse_mode="Markdown", reply_markup=keyboards.flashcard_keyboard(index, False)
        )

    def _reveal_flashcard(call, index: int) -> None:
        word = rt()["words"][index]
        if not word.example:
            try:
                example = provider.generate_example(word.english, word.translation)
                repo.set_example(word.id, example)
                word.example = example
            except AIGenerationError:
                word.example = ""
        text = f"*{word.english}* — _{word.translation}_"
        if word.example:
            text += f"\n\n{word.example}"
        bot.edit_message_text(
            text,
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            parse_mode="Markdown",
            reply_markup=keyboards.flashcard_keyboard(index, True),
        )

    # ------------------------------------------------------------------
    # pronunciation (free TTS, no Claude tokens involved)
    # ------------------------------------------------------------------

    def _send_word_audio(chat_id: int, word) -> None:
        audio = tts.synthesize_speech(word.english)
        if audio is None:
            bot.send_message(chat_id, "Не вдалося згенерувати озвучення, спробуй ще раз.")
            return
        buffer = io.BytesIO(audio)
        buffer.name = f"{word.english}.mp3"
        bot.send_audio(chat_id, buffer, title=word.english)

    def _say_flashcard(call, index: int) -> None:
        _send_word_audio(call.message.chat.id, rt()["words"][index])

    def _say_word_by_id(call, word_id: int) -> None:
        word = repo.get_word(word_id)
        if word is not None:
            _send_word_audio(call.message.chat.id, word)

    # ------------------------------------------------------------------
    # multiple choice
    # ------------------------------------------------------------------

    def _send_mc_question(chat_id: int, index: int) -> None:
        state = rt()
        words = state["words"]
        word = words[index]
        if index not in state["mc_options"]:
            state["mc_options"][index] = exercises.build_multiple_choice_options(repo, word)
        options, _ = state["mc_options"][index]
        text = f"{keyboards.progress_bar(index + 1, len(words))}\n\nЯкий переклад слова *{word.english}*?"
        bot.send_message(
            chat_id, text, parse_mode="Markdown",
            reply_markup=keyboards.options_keyboard("v:mc", index, options),
        )

    def _handle_mc_answer(call, index: int, choice: int) -> None:
        state = rt()
        word = state["words"][index]
        options, correct_index = state["mc_options"][index]
        correct = choice == correct_index
        state["results"].setdefault(word.id, {})["mc_correct"] = correct
        if not state.get("practice_mode"):
            repo.log_review(word.id, clock.today(), EXERCISE_MULTIPLE_CHOICE, 5 if correct else 1)
        feedback = "✅ Правильно!" if correct else f"❌ Правильна відповідь: {options[correct_index]}"
        bot.send_message(call.message.chat.id, feedback)
        if index + 1 < len(state["words"]):
            _send_mc_question(call.message.chat.id, index + 1)
        else:
            _advance_stage(call.message.chat.id)

    # ------------------------------------------------------------------
    # write the answer
    # ------------------------------------------------------------------

    def _ask_write(chat_id: int, index: int) -> None:
        words = rt()["words"]
        word = words[index]
        text = (
            f"{keyboards.progress_bar(index + 1, len(words))}\n\n"
            f"Напиши переклад слова: *{word.english}*" + menu.MENU_HINT
        )
        sent = bot.send_message(chat_id, text, parse_mode="Markdown")
        bot.register_next_step_handler(sent, _handle_write_answer, index=index)

    @guarded
    def _handle_write_answer(message, index: int) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            vocab_session.clear_runtime(ctx.user.id)
            menu.dispatch(nav, message.chat.id)
            return
        state = rt()
        word = state["words"][index]
        correct = exercises.check_write_answer(message.text, word.translation)
        state["results"].setdefault(word.id, {})["write_correct"] = correct
        if not state.get("practice_mode"):
            repo.log_review(word.id, clock.today(), EXERCISE_WRITE, 5 if correct else 1)
        feedback = "✅ Правильно!" if correct else f"❌ Правильна відповідь: {word.translation}"
        bot.send_message(message.chat.id, feedback)
        if index + 1 < len(state["words"]):
            _ask_write(message.chat.id, index + 1)
        else:
            _advance_stage(message.chat.id)

    # ------------------------------------------------------------------
    # sentences
    # ------------------------------------------------------------------

    def _ask_sentence(chat_id: int, group_index: int) -> None:
        groups = rt()["groups"]
        group = groups[group_index]
        words_str = ", ".join(w.english for w in group)
        text = (
            f"{keyboards.progress_bar(group_index + 1, len(groups))}\n\n"
            f"Склади ОДНЕ речення англійською з цими словами (форми можна "
            f"змінювати): {words_str}" + menu.MENU_HINT
        )
        sent = bot.send_message(chat_id, text)
        bot.register_next_step_handler(sent, _handle_sentence_answer, group_index=group_index)

    @guarded
    def _handle_sentence_answer(message, group_index: int) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            vocab_session.clear_runtime(ctx.user.id)
            menu.dispatch(nav, message.chat.id)
            return
        state = rt()
        groups = state["groups"]
        group = groups[group_index]
        try:
            feedback = provider.check_sentence(message.text, [w.english for w in group])
        except AIGenerationError:
            bot.send_message(message.chat.id, "Не вдалося перевірити, спробуй ще раз за хвилину.")
            sent = bot.send_message(message.chat.id, "Напиши речення ще раз:")
            bot.register_next_step_handler(sent, _handle_sentence_answer, group_index=group_index)
            return
        for w in group:
            state["results"].setdefault(w.id, {})["sentence_correct"] = feedback.correct
            if not state.get("practice_mode"):
                repo.log_review(w.id, clock.today(), EXERCISE_SENTENCE, 5 if feedback.correct else 1)
        icon = "✅" if feedback.correct else "❌"
        bot.send_message(message.chat.id, f"{icon} {feedback.message}")
        if group_index + 1 < len(groups):
            _ask_sentence(message.chat.id, group_index + 1)
        else:
            _advance_stage(message.chat.id)

    # ------------------------------------------------------------------
    # reading
    # ------------------------------------------------------------------

    def _send_reading(chat_id: int) -> None:
        words = rt()["words"]
        try:
            text = provider.generate_reading_text([w.english for w in words])
        except AIGenerationError:
            bot.send_message(
                chat_id,
                "Не вдалося згенерувати текст, спробуй ще раз за хвилину.",
                reply_markup=keyboards.single_button("Спробувати ще", "v:read:retry"),
            )
            return
        bot.send_message(chat_id, text, reply_markup=keyboards.single_button("Готово ✅", "v:read:done"))

    def _finish_reading(chat_id: int) -> None:
        state = rt()
        session = state["session"]
        if state.get("practice_mode"):
            bot.send_message(chat_id, "Гарне повторення! 🎉")
        else:
            vocab_session.finalize_session(repo, session, state["results"])
            bot.send_message(chat_id, "День завершено! 🎉 Прогрес слів оновлено. До зустрічі завтра!")
        vocab_session.clear_runtime(ctx.user.id)

    # ------------------------------------------------------------------
    # callback routing
    # ------------------------------------------------------------------

    @bot.callback_query_handler(func=lambda c: c.data.startswith("v:"))
    @guarded
    def handle_vocab_callback(call) -> None:
        bot.answer_callback_query(call.id)
        parts = call.data.split(":")
        action = parts[1]
        chat_id = call.message.chat.id

        if action == "repeat":
            _start_practice_repeat(chat_id)
        elif action == "fc":
            sub, idx = parts[2], int(parts[3])
            if sub == "show":
                _reveal_flashcard(call, idx)
            elif sub == "say":
                _say_flashcard(call, idx)
            elif idx + 1 < len(rt()["words"]):
                _send_flashcard(chat_id, idx + 1)
            else:
                _advance_stage(chat_id)
        elif action == "say":
            _say_word_by_id(call, int(parts[2]))
        elif action == "mc":
            _handle_mc_answer(call, int(parts[2]), int(parts[3]))
        elif action == "read":
            if parts[2] == "done":
                _finish_reading(chat_id)
            elif parts[2] == "retry":
                _send_reading(chat_id)

    return {"today": _show_today, "add": _start_add_prompt}
