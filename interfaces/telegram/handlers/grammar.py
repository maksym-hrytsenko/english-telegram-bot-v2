"""Grammar: curated units from content/grammar/ (theory + exercises), checked
locally - no AI calls.

Flow: "📖 Граматика" -> overview + the grammar menu:
- "▶️ Йти по програмі" opens the next unit of the plan (repository.next_program_topic:
  units queued for review first, then the first unit not marked learned);
- "📋 Список тем" lists every unit with its status, page by page;
- "🔁 Повторення" asks for a unit number and puts that unit at the front of the plan.
An open unit has its own menu (Теорія / Вправи / back).
Theory is sent one block at a time (English, with a toggle to Ukrainian).
Exercises go front to back through the unit (repository.pick_exercise);
multiple choice is answered with inline buttons, the other types with a text
message. After each answer the feedback is sent and the next exercise follows.

Once every exercise of the pass is answered, the unit summary is shown (right
and wrong answers) with the choices: mark the unit learned, repeat (the whole
unit or only the exercises whose latest answer was wrong - a repeat pass
stored in the DB, see repository.start_repeat).
"""

from core.common.i18n import t
from telebot import types

from core.common import clock
from core.grammar import exercises as grammar_exercises
from core.grammar.models import (
    EXERCISE_FILL_BLANK,
    EXERCISE_MATCHING,
    EXERCISE_MULTIPLE_CHOICE,
    EXERCISE_TRANSFORM,
    STATUS_COMPLETED,
    STATUS_LEARNING,
    GrammarExercise,
)
from interfaces.telegram import menu
from interfaces.telegram.context import BotContext, require_access

TOPICS_PER_PAGE = 25

# Legacy Markdown entity openers; theory bodies are validated against them on
# load, titles are not, so they are stripped from titles before sending.
_MARKDOWN_CHARS = str.maketrans("", "", "_*`[")

_ANSWER_HINTS = {
    EXERCISE_FILL_BLANK: '✍️ Напиши, що має стояти замість ___ (або все речення).',
    EXERCISE_TRANSFORM: '✍️ Напиши речення повністю.',
    EXERCISE_MATCHING: '✍️ Напиши пари номер + літера, напр.: 2e 3g 4a … (або лише літери по порядку: e g a …)',
}
_DEFAULT_ANSWER_HINT = '✍️ Напиши правильний варіант.'

# Per-user state of the exercise run: the exercise waiting for an answer and
# the instruction shown last (repeated only when the task group changes).
_runtime: dict[int, dict] = {}

# The unit whose theory/exercises the unit menu buttons refer to. After a
# restart it falls back to the next unit of the plan.
_open_units: dict[int, int] = {}

_SUMMARY_LIMIT = 3500  # Telegram's message limit is 4096
_ANSWER_PREVIEW = 60


def _split_prompt(prompt: str) -> tuple[str | None, str]:
    """Content prompts are "instruction\\n\\nsentence"; a prompt without the
    blank line is the sentence alone."""
    if "\n\n" in prompt:
        instruction, sentence = prompt.split("\n\n", 1)
        return instruction, sentence
    return None, prompt


def _ref_parts(exercise: GrammarExercise) -> tuple[str, str | None]:
    """(task group from the book, item number): "1.1.2" -> ("1.1", "2"). A
    matching exercise is a whole task group, so its ref has no item number."""
    if exercise.exercise_type == EXERCISE_MATCHING:
        return exercise.ref, None
    group, _, item = exercise.ref.rpartition(".")
    return (group, item) if group else (exercise.ref, None)


def _ref_label(exercise: GrammarExercise) -> str:
    group, item = _ref_parts(exercise)
    return f"{group} · №{item}" if item else group


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _ANSWER_PREVIEW else text[: _ANSWER_PREVIEW - 1] + "…"


def _summary_text(unit: int, title: str, results, total: int, completed: bool) -> str:
    right = [r for r in results if r.is_correct]
    wrong = [r for r in results if not r.is_correct]
    lines = [t('📊 Підсумок — Unit {unit}', unit=unit), title, "", t('Правильно: {len} з {total}', len=len(right), total=total)]
    if completed:
        lines.append(t('Статус: ✅ юніт вивчено'))
    if right:
        by_group: dict[str, list[str]] = {}
        for r in right:
            group, item = _ref_parts(r.exercise)
            by_group.setdefault(group, []).extend([f"№{item}"] if item else [])
        lines += ["", t('✅ Правильно ({len}):', len=len(right))]
        lines += [f"{group}: {' '.join(items)}" if items else group for group, items in by_group.items()]
    if wrong:
        lines += ["", t('❌ Помилки ({len}):', len=len(wrong))]
        for r in wrong:
            given = f"«{_short(r.given_answer)}»" if r.given_answer is not None else t('🤷 не знаю')
            correct = _short(grammar_exercises.correct_answer_text(r.exercise))
            lines.append(f"{_ref_label(r.exercise)} — {given} → {correct}")
    text = "\n".join(lines)
    return text if len(text) <= _SUMMARY_LIMIT else text[: _SUMMARY_LIMIT - 1] + "…"


def _summary_keyboard(completed: bool, in_review: bool) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    if in_review:
        markup.add(types.InlineKeyboardButton(t('✅ Повторення завершено'), callback_data="g:done"))
    elif not completed:
        markup.add(types.InlineKeyboardButton(t('✅ Позначити юніт вивченим'), callback_data="g:done"))
    markup.add(types.InlineKeyboardButton(t('🔁 Повторити'), callback_data="g:rep"))
    return markup


def _repeat_keyboard(wrong_count: int) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(t('🔁 Весь юніт'), callback_data="g:rep:all"))
    if wrong_count:
        markup.add(types.InlineKeyboardButton(t('❌ Лише помилки ({count})', count=wrong_count), callback_data="g:rep:wrong"))
    return markup


def _status_icon(topic, review: set[int]) -> str:
    if topic.id in review:
        return "🔁"
    if topic.status == STATUS_COMPLETED:
        return "✅"
    if topic.status == STATUS_LEARNING:
        return "▶️"
    return "⬜"


def _topics_page_text(topics, review: set[int], next_topic, page: int, pages: int) -> str:
    done = sum(1 for t in topics if t.status == STATUS_COMPLETED)
    lines = [
        t('📋 Теми граматики — вивчено {done} з {len} (сторінка {v}/{pages})', done=done, len=len(topics), v=page + 1, pages=pages),
        t('✅ вивчено · ▶️ почато · 🔁 у черзі повторення · ⬜ не почато'),
    ]
    if next_topic is not None:
        lines.append(t('👉 Далі по програмі: {index}. {title}', index=next_topic.order_index, title=next_topic.title))
    lines.append("")
    for topic in topics[page * TOPICS_PER_PAGE : (page + 1) * TOPICS_PER_PAGE]:
        lines.append(f"{_status_icon(topic, review)} {topic.order_index}. {topic.title}")
    return "\n".join(lines)


def _topics_page_keyboard(page: int, pages: int) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    row = []
    if page > 0:
        row.append(types.InlineKeyboardButton("◀️", callback_data=f"g:list:{page - 1}"))
    if page + 1 < pages:
        row.append(types.InlineKeyboardButton("▶️", callback_data=f"g:list:{page + 1}"))
    if row:
        markup.row(*row)
    return markup


def _theory_text(block, index: int, total: int, ukrainian: bool) -> str:
    title = (block.title_uk if ukrainian else block.title).translate(_MARKDOWN_CHARS)
    body = block.body_uk if ukrainian else block.body
    return f"📘 *{title}* ({index + 1}/{total})\n\n{body}"


def _theory_keyboard(index: int, total: int, ukrainian: bool, has_uk: bool) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    row = []
    if has_uk:
        lang = "en" if ukrainian else "uk"
        label = "🇬🇧 English" if ukrainian else t('🇺🇦 Українською')
        row.append(types.InlineKeyboardButton(label, callback_data=f"g:lang:{index}:{lang}"))
    if index + 1 < total:
        row.append(types.InlineKeyboardButton(t('Далі →'), callback_data=f"g:th:{index + 1}"))
    else:
        row.append(types.InlineKeyboardButton(t('✏️ До вправ'), callback_data="g:ex"))
    markup.row(*row)
    return markup


def _exercise_keyboard(exercise: GrammarExercise) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    if exercise.exercise_type == EXERCISE_MULTIPLE_CHOICE:
        for i, option in enumerate(exercise.options or []):
            markup.add(types.InlineKeyboardButton(option, callback_data=f"g:mc:{exercise.ref}:{i}"))
    row = []
    if exercise.prompt_uk:
        row.append(types.InlineKeyboardButton(t('🇺🇦 Переклад'), callback_data=f"g:tr:{exercise.ref}"))
    row.append(types.InlineKeyboardButton(t('🤷 Не знаю'), callback_data=f"g:skip:{exercise.ref}"))
    markup.row(*row)
    # No "finish" button on every exercise (too easy to hit by accident): a run
    # ends with the unit summary; the bottom menu is the way out mid-unit.
    return markup


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    repo = ctx.grammar_repo
    guarded = require_access(bot)

    def rt() -> dict:
        return _runtime.setdefault(ctx.user.id, {})

    def _topic():
        """The open unit (see _open_units), else the next unit of the plan."""
        topic_id = _open_units.get(ctx.user.id)
        topic = repo.get_topic(topic_id) if topic_id is not None else repo.next_program_topic()
        if topic is None or not repo.has_content(topic.id):
            return None
        _open_units[ctx.user.id] = topic.id
        return topic

    def _reset(chat_id: int) -> None:
        _runtime.pop(ctx.user.id, None)
        bot.clear_step_handler_by_chat_id(chat_id)

    # ------------------------------------------------------------------
    # section entry: overview + programme / list / review
    # ------------------------------------------------------------------

    @bot.message_handler(commands=["grammar"])
    @guarded
    def handle_grammar(message):
        _show_overview(message.chat.id)

    def _show_overview(chat_id: int) -> None:
        _reset(chat_id)
        _open_units.pop(ctx.user.id, None)
        topics = repo.list_topics()
        done = sum(1 for t in topics if t.status == STATUS_COMPLETED)
        lines = [t('📖 Граматика'), "", t('Вивчено тем: {done} з {len}', done=done, len=len(topics))]
        next_topic = repo.next_program_topic()
        if next_topic is not None:
            lines.append(t('👉 Далі по програмі: {index}. {title}', index=next_topic.order_index, title=next_topic.title))
        review = repo.review_queue()
        if review:
            units = ", ".join(str(repo.get_topic(t).order_index) for t in review)
            lines.append(t('🔁 У черзі повторення: {units}', units=units))
        lines += ["", t('Обери в меню внизу 👇')]
        bot.send_message(chat_id, "\n".join(lines), reply_markup=menu.keyboard(menu.GRAMMAR_MENU))

    def _go_program(chat_id: int) -> None:
        _reset(chat_id)
        topic = repo.next_program_topic()
        if topic is None:
            bot.send_message(chat_id, t('🎉 Усі теми граматики пройдено!'), reply_markup=menu.keyboard(menu.GRAMMAR_MENU))
            return
        _open_unit(chat_id, topic)

    def _open_unit(chat_id: int, topic) -> None:
        _reset(chat_id)
        _open_units[ctx.user.id] = topic.id
        if not repo.has_content(topic.id):
            bot.send_message(chat_id, t('Контент цього юніту ще не завантажено.'))
            return
        total = len(repo.get_exercises(topic.id))
        attempted = len(repo.attempted_refs(topic.id))
        solved = len(repo.solved_refs(topic.id))
        lines = [
            f"📖 *Unit {topic.order_index}*",
            topic.title.translate(_MARKDOWN_CHARS),
            "",
            t('Теорія: {len} блоків', len=len(repo.get_theory(topic.id))),
            t('Вправи: виконано {attempted} з {total}, правильно хоча б раз — {solved}', attempted=attempted, total=total, solved=solved),
        ]
        if topic.id in repo.review_queue():
            lines.append(t('🔁 Тема в черзі повторення'))
        elif topic.status == STATUS_COMPLETED:
            lines.append(t('Статус: ✅ вивчено'))
        queue = repo.repeat_queue(topic.id)
        if queue:
            lines.append(t('Триває повтор вправ: залишилось {len}', len=len(queue)))
        elif total and attempted >= total:
            lines.append(t('Усі вправи пройдено — «✏️ Вправи» покаже підсумок.'))
        lines += ["", t('Обери «📘 Теорія» або «✏️ Вправи» в меню внизу 👇')]
        bot.send_message(
            chat_id, "\n".join(lines), parse_mode="Markdown", reply_markup=menu.keyboard(menu.GRAMMAR_UNIT_MENU)
        )

    def _show_topics(chat_id: int, page: int = 0, call=None) -> None:
        topics = repo.list_topics()
        pages = max(1, -(-len(topics) // TOPICS_PER_PAGE))
        page = min(max(page, 0), pages - 1)
        text = _topics_page_text(topics, set(repo.review_queue()), repo.next_program_topic(), page, pages)
        markup = _topics_page_keyboard(page, pages)
        if call is not None:
            bot.edit_message_text(text, chat_id=chat_id, message_id=call.message.message_id, reply_markup=markup)
        else:
            _reset(chat_id)
            bot.send_message(chat_id, text, reply_markup=markup)

    def _ask_review(chat_id: int) -> None:
        _reset(chat_id)
        count = len(repo.list_topics())
        sent = bot.send_message(
            chat_id,
            t('🔁 Напиши номер теми (1–{count}), яку хочеш повторити. Вона стане першою в плані «▶️ Йти по програмі».', count=count) + menu.hint(),
        )
        bot.register_next_step_handler(sent, _handle_review_number)

    @guarded
    def _handle_review_number(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            menu.dispatch(nav, message.chat.id)
            return
        text = (message.text or "").strip().lstrip("№#").strip()
        topic = repo.get_topic_by_unit(int(text)) if text.isdigit() else None
        if topic is None:
            count = len(repo.list_topics())
            sent = bot.send_message(message.chat.id, t('Потрібен номер теми від 1 до {count}.', count=count) + menu.hint())
            bot.register_next_step_handler(sent, _handle_review_number)
            return
        repo.add_to_review(topic.id)
        if repo.pick_exercise(topic.id) is None:  # already gone through: go through all of it again
            repo.start_repeat(topic.id, [e.ref for e in repo.get_exercises(topic.id)])
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(t('▶️ Почати зараз'), callback_data="g:prog"))
        bot.send_message(
            message.chat.id,
            t('🔁 Тему {index} «{title}» додано на початок плану. Вона відкриється в «▶️ Йти по програмі».', index=topic.order_index, title=topic.title),
            reply_markup=markup,
        )

    # ------------------------------------------------------------------
    # theory
    # ------------------------------------------------------------------

    def _start_theory(chat_id: int) -> None:
        _reset(chat_id)
        _send_theory(chat_id, 0)

    def _send_theory(chat_id: int, index: int) -> None:
        topic = _topic()
        blocks = repo.get_theory(topic.id) if topic else []
        if not 0 <= index < len(blocks):
            bot.send_message(chat_id, t('Теорію не знайдено.'))
            return
        block = blocks[index]
        bot.send_message(
            chat_id,
            _theory_text(block, index, len(blocks), ukrainian=False),
            parse_mode="Markdown",
            reply_markup=_theory_keyboard(index, len(blocks), False, block.body_uk is not None),
        )

    def _toggle_theory(call, index: int, ukrainian: bool) -> None:
        topic = _topic()
        blocks = repo.get_theory(topic.id) if topic else []
        if not 0 <= index < len(blocks):
            return
        block = blocks[index]
        bot.edit_message_text(
            _theory_text(block, index, len(blocks), ukrainian),
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            parse_mode="Markdown",
            reply_markup=_theory_keyboard(index, len(blocks), ukrainian, block.body_uk is not None),
        )

    # ------------------------------------------------------------------
    # exercises
    # ------------------------------------------------------------------

    def _start_exercises(chat_id: int) -> None:
        _runtime.pop(ctx.user.id, None)
        _send_exercise(chat_id)

    def _send_exercise(chat_id: int) -> None:
        bot.clear_step_handler_by_chat_id(chat_id)  # never two live answer handlers
        topic = _topic()
        if topic is None:
            bot.send_message(chat_id, t('Вправ не знайдено.'))
            return
        exercise = repo.pick_exercise(topic.id)
        if exercise is None:
            _show_summary(chat_id)
            return
        state = rt()
        state["ref"] = exercise.ref

        queue = repo.repeat_queue(topic.id)
        if queue:
            progress = t('повтор, залишилось {len}', len=len(queue))
        else:
            progress = f"{len(repo.attempted_refs(topic.id)) + 1}/{len(repo.get_exercises(topic.id))}"
        instruction, sentence = _split_prompt(exercise.prompt)
        parts = [t('✏️ Вправа {label} ({progress})', label=_ref_label(exercise), progress=progress)]
        if instruction and instruction != state.get("instruction"):
            parts.append(instruction)
        state["instruction"] = instruction
        parts.append(sentence)
        if exercise.exercise_type == EXERCISE_MATCHING:
            parts.append(grammar_exercises.matching_columns(exercise.items, exercise.options, exercise.item_start))
        if exercise.exercise_type == EXERCISE_MULTIPLE_CHOICE:
            parts.append(t('Обери відповідь:'))
        else:
            parts.append(t(_ANSWER_HINTS.get(exercise.exercise_type, _DEFAULT_ANSWER_HINT)) + menu.hint())

        # Plain text on purpose: "___" would open an italic entity in Markdown.
        sent = bot.send_message(chat_id, "\n\n".join(parts), reply_markup=_exercise_keyboard(exercise))
        if exercise.exercise_type != EXERCISE_MULTIPLE_CHOICE:
            bot.register_next_step_handler(sent, _handle_text_answer)

    def _current_exercise(ref: str | None = None) -> GrammarExercise | None:
        """The exercise waiting for an answer (and, if `ref` is given, only if it is that one)."""
        current = rt().get("ref")
        topic = _topic()
        if current is None or topic is None or (ref is not None and ref != current):
            return None
        return repo.get_exercise(topic.id, current)

    @guarded
    def _handle_text_answer(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            _runtime.pop(ctx.user.id, None)
            menu.dispatch(nav, message.chat.id)
            return
        exercise = _current_exercise()
        if exercise is None or exercise.exercise_type == EXERCISE_MULTIPLE_CHOICE:
            return  # stray text left over from a finished/abandoned run
        answer = (message.text or "").strip()
        if not answer:
            sent = bot.send_message(message.chat.id, t('Напиши відповідь текстом.') + menu.hint())
            bot.register_next_step_handler(sent, _handle_text_answer)
            return
        if exercise.exercise_type == EXERCISE_MATCHING:
            matching = grammar_exercises.check_matching(exercise, answer)
            if not matching.complete:
                sent = bot.send_message(
                    message.chat.id,
                    t('Бракує пар для: ') + ", ".join(map(str, matching.missing))
                    + t('. Надішли всі пари разом, напр.: 2e 3g 4a …') + menu.hint(),
                )
                bot.register_next_step_handler(sent, _handle_text_answer)
                return
            _finish_exercise(message.chat.id, exercise, matching.correct, matching.message, answer)
            return
        feedback = grammar_exercises.check_curated_text(exercise, answer)
        _finish_exercise(message.chat.id, exercise, feedback.correct, feedback.message, answer)

    def _answer_choice(chat_id: int, ref: str, index: int) -> None:
        exercise = _current_exercise(ref)
        if exercise is None or exercise.exercise_type != EXERCISE_MULTIPLE_CHOICE:
            bot.send_message(chat_id, t('Це завдання вже неактуальне.'))
            return
        feedback = grammar_exercises.check_curated_choice(exercise, index)
        chosen = exercise.options[index] if 0 <= index < len(exercise.options) else None
        _finish_exercise(chat_id, exercise, feedback.correct, feedback.message, chosen)

    def _skip(chat_id: int, ref: str) -> None:
        exercise = _current_exercise(ref)
        if exercise is None:
            bot.send_message(chat_id, t('Це завдання вже неактуальне.'))
            return
        if exercise.exercise_type == EXERCISE_MATCHING:
            pairs = [
                grammar_exercises.matching_pair_text(exercise, n, letter)
                for n, letter in zip(exercise.item_labels(), exercise.answers)
            ]
            message = (
                t('🤷 Правильна відповідь: {key}\n\n', key=grammar_exercises.matching_answer_key(exercise)) + "\n".join(pairs)
            )
        else:
            message = t('🤷 Правильна відповідь: ') + " / ".join(exercise.answers)
        if exercise.explanation:
            message += f"\n\n💡 {exercise.explanation}"
        _finish_exercise(chat_id, exercise, False, message, None)

    def _finish_exercise(
        chat_id: int, exercise: GrammarExercise, correct: bool, message: str, given_answer: str | None
    ) -> None:
        """Logs the attempt, sends the feedback (with the Ukrainian explanation
        on request) and moves on to the next exercise - or to the summary."""
        topic = _topic()
        repo.record_attempt(
            topic.id, exercise.exercise_type, correct, clock.now(), exercise_ref=exercise.ref, given_answer=given_answer
        )
        ctx.record_activity(chat_id)
        rt()["ref"] = None
        icon = "✅ " if correct else "❌ "
        markup = None
        if exercise.explanation_uk:
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton(t('🇺🇦 Пояснення українською'), callback_data=f"g:why:{exercise.ref}"))
        bot.send_message(chat_id, icon + message, reply_markup=markup)
        _send_exercise(chat_id)

    def _send_translation(chat_id: int, ref: str) -> None:
        topic = _topic()
        exercise = repo.get_exercise(topic.id, ref) if topic else None
        if exercise is None or not exercise.prompt_uk:
            return
        instruction_uk, sentence_uk = _split_prompt(exercise.prompt_uk)
        if exercise.exercise_type == EXERCISE_MATCHING:
            parts = [instruction_uk, sentence_uk] if instruction_uk else [sentence_uk]
            if exercise.items_uk and exercise.options_uk:
                parts.append(grammar_exercises.matching_columns(exercise.items_uk, exercise.options_uk, exercise.item_start))
            bot.send_message(chat_id, t("🇺🇦 ") + "\n\n".join(parts))
            return
        bot.send_message(chat_id, t("🇺🇦 ") + sentence_uk)

    def _send_explanation_uk(chat_id: int, ref: str) -> None:
        topic = _topic()
        exercise = repo.get_exercise(topic.id, ref) if topic else None
        if exercise is not None and exercise.explanation_uk:
            bot.send_message(chat_id, f"💡 {exercise.explanation_uk}")

    # ------------------------------------------------------------------
    # summary: mark learned / repeat
    # ------------------------------------------------------------------

    def _show_summary(chat_id: int) -> None:
        _reset(chat_id)
        topic = _topic()
        results = repo.latest_results(topic.id)
        total = len(repo.get_exercises(topic.id))
        completed = topic.status == STATUS_COMPLETED
        bot.send_message(
            chat_id,
            _summary_text(topic.order_index, topic.title, results, total, completed),
            reply_markup=_summary_keyboard(completed, topic.id in repo.review_queue()),
        )

    def _confirm_learned(chat_id: int) -> None:
        """Marking a unit learned moves the plan on, so it is asked first."""
        topic = _topic()
        if topic.id in repo.review_queue():
            question = t('Завершити повторення Unit {index} і прибрати його з черги?', index=topic.order_index)
        else:
            question = t('Ви впевнені, що хочете позначити Unit {index} вивченим?', index=topic.order_index)
        markup = types.InlineKeyboardMarkup()
        markup.row(
            types.InlineKeyboardButton(t('✅ Так'), callback_data="g:done:yes"),
            types.InlineKeyboardButton(t('❌ Ні'), callback_data="g:done:no"),
        )
        bot.send_message(chat_id, question, reply_markup=markup)

    def _mark_learned(chat_id: int) -> None:
        """Marks the open unit learned and takes it off the review queue; the
        plan moves on to the next unit."""
        topic = _topic()
        repo.complete_topic(topic.id, clock.now())
        repo.remove_from_review(topic.id)
        lines = [t('✅ Unit {index} позначено як вивчений.', index=topic.order_index)]
        next_topic = repo.next_program_topic()
        markup = None
        if next_topic is None:
            lines.append(t('🎉 Усі теми граматики пройдено!'))
        else:
            lines.append(t('👉 Далі по програмі: {index}. {title}', index=next_topic.order_index, title=next_topic.title))
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton(t('▶️ Далі по програмі'), callback_data="g:prog"))
        bot.send_message(chat_id, "\n".join(lines), reply_markup=markup)

    def _ask_repeat(chat_id: int) -> None:
        topic = _topic()
        wrong = [r for r in repo.latest_results(topic.id) if not r.is_correct]
        bot.send_message(chat_id, t('🔁 Що повторити?'), reply_markup=_repeat_keyboard(len(wrong)))

    def _start_repeat(chat_id: int, only_wrong: bool) -> None:
        topic = _topic()
        if only_wrong:
            refs = [r.exercise.ref for r in repo.latest_results(topic.id) if not r.is_correct]
            if not refs:
                bot.send_message(chat_id, t('Помилок немає — повторювати нічого 🎉'))
                return
        else:
            refs = [e.ref for e in repo.get_exercises(topic.id)]
        repo.start_repeat(topic.id, refs)
        _runtime.pop(ctx.user.id, None)
        bot.send_message(chat_id, t('🔁 Повторюємо: {len} вправ.', len=len(refs)))
        _send_exercise(chat_id)

    # ------------------------------------------------------------------
    # callback routing
    # ------------------------------------------------------------------

    @bot.callback_query_handler(func=lambda c: c.data.startswith("g:"))
    @guarded
    def handle_grammar_callback(call) -> None:
        bot.answer_callback_query(call.id)
        parts = call.data.split(":")
        action = parts[1]
        chat_id = call.message.chat.id

        if action == "th":
            _send_theory(chat_id, int(parts[2]))
        elif action == "lang":
            _toggle_theory(call, int(parts[2]), ukrainian=parts[3] == "uk")
        elif action == "ex":
            _start_exercises(chat_id)
        elif action == "mc":
            _answer_choice(chat_id, parts[2], int(parts[3]))
        elif action == "skip":
            _skip(chat_id, parts[2])
        elif action == "tr":
            _send_translation(chat_id, parts[2])
        elif action == "why":
            _send_explanation_uk(chat_id, parts[2])
        elif action == "prog":
            _go_program(chat_id)
        elif action == "list":
            _show_topics(chat_id, int(parts[2]), call=call)
        elif action == "done":
            if len(parts) == 2:
                _confirm_learned(chat_id)
            elif parts[2] == "yes":
                # drop the Так/Ні buttons so the answer can't be sent twice
                bot.edit_message_text(t('{text} — так', text=call.message.text), chat_id=chat_id, message_id=call.message.message_id)
                _mark_learned(chat_id)
            else:
                bot.edit_message_text(
                    t('Добре, юніт не позначено. Повернутись до нього можна будь-коли.'),
                    chat_id=chat_id,
                    message_id=call.message.message_id,
                )
        elif action == "rep":
            if len(parts) == 2:
                _ask_repeat(chat_id)
            else:
                _start_repeat(chat_id, only_wrong=parts[2] == "wrong")

    return {
        "grammar": _show_overview,
        "grammar_program": _go_program,
        "grammar_list": _show_topics,
        "grammar_review": _ask_review,
        "grammar_theory": _start_theory,
        "grammar_exercises": _start_exercises,
    }
