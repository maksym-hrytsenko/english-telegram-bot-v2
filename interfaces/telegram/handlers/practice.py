"""🎯 Тренування (SPEC.md 8): eight task types, one at a time or mixed.

The practice menu (bottom keyboard) has "🎲 Грати мікс" on top and a button
per task type under it. A type's button starts an endless run of tasks of
only that type (fetched BATCH_SIZE at a time); "🎲 Грати мікс" first asks,
with a checklist, which types to mix ("Грати всі режими" skips the choice).
The run goes on until the user leaves through the bottom menu (then a summary
of the session is shown) or the tasks run out ("Робота над помилками"). The
blitz is different: a 60-second timer.

Tasks come from core/practice/pool.py (never-answered first, AI once the
prepared ones are used up); every answer is stored, a wrong one puts the task
into "🔁 Робота над помилками". Messages are plain text: "___" and user
input would break Telegram Markdown.

Callbacks (prefix "pr:", <tid> = practice_tasks.id, so a tap on an old
message is recognised as stale):
    pr:mx:t:<mode> / pr:mx:go / pr:mx:all   mix checklist: toggle, play chosen, play all
    pr:b:<tid>:<i> / pr:b:<tid>:x           build: word button <i>, erase the last one
    pr:e:<tid>:<i> / pr:e2:<tid>:<i>        find error: the word <i>, then correction option <i>
    pr:o:<tid>:<i>                          option <i> (definition, collocation, dialogue, blitz)
    pr:say:<tid>:n|s                        dictation: play again normally / slowly
    pr:skip:<tid>                           "🤷 Не знаю"
    pr:ok:<tid>                             "✏️ Це автокорекція — зарахувати" (dictation)
    pr:bz:go                                start the blitz timer
"""

from core.common.i18n import t
import io
import logging
import random
import threading
import time

from telebot import types

from core.common import clock, tts
from core.practice import pool
from core.practice import tasks as practice_tasks
from core.practice.modes import (
    BLITZ,
    BUILD,
    COLLOCATION,
    DEFINITION,
    DIALOGUE,
    DICTATION,
    FIND_ERROR,
    MISTAKES,
    PRACTICE_MODES,
    get_mode,
)
from interfaces.telegram import keyboards, menu
from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)

BATCH_SIZE = 10  # tasks fetched at a time for an endless run
BLITZ_SECONDS = 60
BLITZ_BATCH = 30  # tasks fetched for a blitz at once (more are fetched if they run out)
SKIP_LABEL = '🤷 Не знаю'

# Per-user state of the round in progress; single user, lost on restart (the
# answers themselves are already in the DB).
_active: dict[int, dict] = {}
# Last checklist of the mix, so "🎲 Грати мікс" opens with it ticked.
_mix_choice: dict[int, set[str]] = {}
# task id -> was it in the mistakes list before the last (wrong) answer; for
# "✏️ Це автокорекція", which can come after the round is over.
_last_answers: dict[int, dict[int, bool]] = {}


def _start_timer(seconds: float, callback) -> threading.Timer:
    """Separate so tests can replace it (no real 60-second threads)."""
    timer = threading.Timer(seconds, callback)
    timer.daemon = True
    timer.start()
    return timer


def _blitz_multiplier(streak: int) -> int:
    if streak >= 6:
        return 3
    if streak >= 3:
        return 2
    return 1


def _markup(rows: list[list[tuple[str, str]]]) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    for row in rows:
        if row:
            markup.row(*[types.InlineKeyboardButton(text, callback_data=data) for text, data in row])
    return markup


def _chunks(items: list, size: int) -> list[list]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    repo = ctx.practice_repo
    provider = ctx.provider
    guarded = require_access(bot)
    user_id = ctx.user.id

    def state() -> dict:
        return _active.get(user_id, {})

    def _end_run(chat_id: int | None = None) -> None:
        """Ends whatever is in progress. A run of tasks the user has answered
        something in gets its summary (when `chat_id` is given); a blitz left
        before the timer ran out is just dropped."""
        run = _active.pop(user_id, None)
        if not run:
            return
        if run.get("timer"):
            run["timer"].cancel()
        if chat_id is not None and run.get("kind") == "round" and run["index"]:
            _send_summary(chat_id, run, markup=None)

    def _on_navigation(action: str, chat_id: int) -> None:
        # Any menu tap ends the run on screen; the practice actions start their own.
        if _active.get(user_id):
            bot.clear_step_handler_by_chat_id(chat_id)
            _end_run(chat_id)

    menu.on_navigation("practice", _on_navigation)

    # ------------------------------------------------------------------
    # menu, mix checklist
    # ------------------------------------------------------------------

    @bot.message_handler(commands=["practice", "game"])
    @guarded
    def handle_practice(message):
        _show_practice_menu(message.chat.id)

    def _show_practice_menu(chat_id: int) -> None:
        _end_run(chat_id)
        lines = [t('🎯 Тренування\n'), t('{LABEL} — завдання різних типів упереміш (обери, яких саме)', LABEL=menu.label(menu.PRACTICE_MIX_LABEL))]
        lines.extend(f"{menu.label(m.label)} — {t(m.description)}" for m in PRACTICE_MODES)
        mistakes = repo.count_mistakes(user_id)
        if mistakes:
            lines.append(t('\nУ роботі над помилками: {mistakes}.', mistakes=mistakes))
        lines.append(t('\nОбери в меню внизу 👇'))
        bot.send_message(chat_id, "\n".join(lines), reply_markup=menu.keyboard(menu.PRACTICE_MENU))

    def _mix_markup() -> types.InlineKeyboardMarkup:
        chosen = _mix_choice.get(user_id, set())
        rows = [[(f"{'✅' if m.key in chosen else '⬜'} {menu.label(m.label)}", f"pr:mx:t:{m.key}")] for m in PRACTICE_MODES]
        rows.append([(t('▶️ Грати вибрані ({len})', len=len(chosen)), "pr:mx:go")])
        rows.append([(t('🎲 Грати всі режими'), "pr:mx:all")])
        return _markup(rows)

    MIX_TEXT = (
        '🎲 Мікс\n\nВідміть режими, які хочеш бачити в міксі, і тисни «▶️ Грати вибрані» — або одразу «🎲 Грати всі режими».'
    )

    def _show_mix_picker(chat_id: int) -> None:
        _end_run(chat_id)
        bot.send_message(chat_id, t(MIX_TEXT), reply_markup=_mix_markup())

    def _toggle_mix(call, mode_key: str) -> None:
        if get_mode(mode_key) is None:
            return
        chosen = _mix_choice.setdefault(user_id, set())
        chosen.symmetric_difference_update({mode_key})
        bot.edit_message_text(
            t(MIX_TEXT), chat_id=call.message.chat.id, message_id=call.message.message_id, reply_markup=_mix_markup()
        )

    def _play_mix(chat_id: int, all_modes: bool) -> None:
        if all_modes:
            modes = [m.key for m in PRACTICE_MODES]
        else:
            chosen = _mix_choice.get(user_id, set())
            modes = [m.key for m in PRACTICE_MODES if m.key in chosen]
            if not modes:
                bot.send_message(chat_id, t('Відміть хоча б один режим або тисни «🎲 Грати всі режими».'))
                return
        _start_round(chat_id, modes, mix=True)

    # ------------------------------------------------------------------
    # a run: endless tasks of one mode or a mix, BATCH_SIZE fetched at a time
    # ------------------------------------------------------------------

    def _preparing_notice(chat_id: int):
        def notify() -> None:
            bot.send_message(chat_id, t('⏳ Нові завдання цього типу закінчились — готую ще, це кілька секунд…'))

        return notify

    def _fetch(chat_id: int, mode: str, count: int, exclude: set[int]) -> list:
        if mode == MISTAKES:
            return repo.mistake_tasks(user_id, count, exclude)
        return pool.next_tasks(repo, provider, user_id, mode, count, exclude, on_generate=_preparing_notice(chat_id))

    def _collect(chat_id: int, modes: list[str], exclude: set[int]) -> list:
        """The next BATCH_SIZE tasks, spread evenly over `modes` (in random
        order), none of `exclude` (already shown in this run); what a mode
        can't fill (the mistakes list is used up) goes to the others."""
        order = list(modes)
        random.shuffle(order)
        wanted = {m: 0 for m in modes}
        for i in range(BATCH_SIZE):
            wanted[order[i % len(order)]] += 1
        collected: list = []
        missing = 0
        for mode in order:
            got = _fetch(chat_id, mode, wanted[mode], exclude | {t.id for t in collected})
            collected += got
            missing += wanted[mode] - len(got)
        fillers = [m for m in order if m != MISTAKES]
        for mode in fillers:
            if missing <= 0:
                break
            got = _fetch(chat_id, mode, missing, exclude | {t.id for t in collected})
            collected += got
            missing -= len(got)
        random.shuffle(collected)
        return collected

    def _start_round(chat_id: int, modes: list[str], mix: bool) -> None:
        _end_run(chat_id)
        if modes == [MISTAKES] and repo.count_mistakes(user_id) == 0:
            bot.send_message(
                chat_id,
                t('🔁 У роботі над помилками зараз порожньо 🎉\nСюди потрапляє кожне завдання, де ти помилився.'),
                reply_markup=menu.keyboard(menu.PRACTICE_MENU),
            )
            return
        round_tasks = _collect(chat_id, modes, set())
        if not round_tasks:
            bot.send_message(chat_id, t('Не вдалося підготувати завдання, спробуй ще раз за хвилину.'))
            return
        _active[user_id] = {
            "kind": "round",
            "mix": mix,
            "modes": modes,
            "tasks": round_tasks,
            "index": 0,
            "correct": 0,
            "wrong": [],
            "current": None,
        }
        _last_answers[user_id] = {}
        if mix:
            intro = t('🎲 Мікс: ') + ", ".join(menu.label(get_mode(m).label) for m in modes)
        else:
            mode = get_mode(modes[0])
            description = t(mode.description)
            intro = f"{menu.label(mode.label)}\n{description[:1].upper() + description[1:]}."
        bot.send_message(
            chat_id,
            t('{intro}\n\nЗавдання йтимуть одне за одним, скільки захочеш. Коли набридне — тисни «{LABEL}», покажу підсумок.', intro=intro, LABEL=menu.label(menu.BACK_TO_PRACTICE_LABEL)),
            reply_markup=menu.keyboard(menu.PRACTICE_RUN_MENU),
        )
        _send_task(chat_id)

    def _send_task(chat_id: int) -> None:
        run = state()
        bot.clear_step_handler_by_chat_id(chat_id)  # never a live text answer for an old task
        if run.get("kind") != "round":
            return
        if run["index"] >= len(run["tasks"]):
            run["tasks"] += _collect(chat_id, run["modes"], {t.id for t in run["tasks"]})
        if run["index"] >= len(run["tasks"]):
            _finish_round(chat_id)  # nothing left to show (the mistakes list is used up)
            return
        task = run["tasks"][run["index"]]
        answered = run["index"]
        score = t(' · правильно {run} з {answered}', run=run['correct'], answered=answered) if answered else ""
        head = t('Завдання {v}{score}\n', v=answered + 1, score=score)
        run["current"] = {"task": task, "head": head}
        _RENDERERS[task.mode](chat_id, task, run["current"])

    def _current(chat_id: int, task_id: int) -> dict | None:
        current = state().get("current")
        if current is None or current["task"].id != task_id:
            bot.send_message(chat_id, t('Це завдання вже неактуальне.'))
            return None
        return current

    def _grade(chat_id: int, correct: bool, feedback: str, markup=None) -> None:
        """Stores the answer to the current task, sends the verdict, moves on."""
        run = state()
        task = run["current"]["task"]
        run["current"] = None
        was_in_mistakes = repo.record_answer(user_id, task.id, correct, clock.now())
        ctx.record_activity(chat_id)
        _last_answers.setdefault(user_id, {})[task.id] = was_in_mistakes
        if correct:
            run["correct"] += 1
        else:
            run["wrong"].append(task.id)
        bot.send_message(chat_id, (t('✅ Правильно!\n\n') if correct else "❌ ") + feedback, reply_markup=markup)
        run["index"] += 1
        _send_task(chat_id)

    def _finish_round(chat_id: int) -> None:
        """The run ran out of tasks by itself (only possible when it draws on
        the mistakes list alone)."""
        run = _active.pop(user_id)
        bot.send_message(chat_id, t('🎉 Завдання з помилками на цей раз закінчилися.'))
        _send_summary(chat_id, run, markup=menu.keyboard(menu.PRACTICE_MENU))

    def _send_summary(chat_id: int, run: dict, markup) -> None:
        answered = run["index"]
        repo.record_round(user_id, clock.now())
        lines = [t('🏁 Тренування завершено. Відповідей: {answered}, правильно: {run}.', answered=answered, run=run['correct'])]
        if run["wrong"]:
            lines.append(t('Завдання з помилками ({len}) — у «🔁 Робота над помилками».', len=len(run['wrong'])))
        else:
            lines.append(t('Без жодної помилки! 🎉'))
        bot.send_message(chat_id, "\n".join(lines), reply_markup=markup)

    def _skip(chat_id: int, task_id: int) -> None:
        current = _current(chat_id, task_id)
        if current is None:
            return
        task = current["task"]
        _grade(chat_id, False, t('Нічого страшного.\n\n') + _ANSWER_TEXT[task.mode](task.payload))

    def _close_question(call, suffix: str) -> None:
        """Freezes an answered question: its buttons go, what was chosen is added."""
        bot.edit_message_text(
            f"{call.message.text}\n\n{suffix}", chat_id=call.message.chat.id, message_id=call.message.message_id
        )

    # --- 🧱 build -------------------------------------------------------

    def _build_text(current: dict) -> str:
        task = current["task"]
        chosen = [current["tiles"][i] for i in current["chosen"]]
        return (
            t('{current}🧱 Збери речення англійською:\n\n🇺🇦 {payload}\n\n✏️ {text}', current=current['head'], payload=task.payload['uk'], text=practice_tasks.assembled_text(chosen))
        )

    def _build_markup(current: dict) -> types.InlineKeyboardMarkup:
        tid = current["task"].id
        left = [(tile, f"pr:b:{tid}:{i}") for i, tile in enumerate(current["tiles"]) if i not in current["chosen"]]
        rows = _chunks(left, 3)
        controls = [(t(SKIP_LABEL), f"pr:skip:{tid}")]
        if current["chosen"]:
            controls.insert(0, (t('↩️ Стерти'), f"pr:b:{tid}:x"))
        return _markup([*rows, controls])

    def _render_build(chat_id: int, task, current: dict) -> None:
        current["tiles"] = practice_tasks.build_tiles(task.payload)
        current["chosen"] = []
        bot.send_message(chat_id, _build_text(current), reply_markup=_build_markup(current))

    def _tap_build(call, task_id: int, arg: str) -> None:
        chat_id = call.message.chat.id
        current = _current(chat_id, task_id)
        if current is None:
            return
        if arg == "x":
            if current["chosen"]:
                current["chosen"].pop()
        else:
            index = int(arg)
            if index in current["chosen"] or index >= len(current["tiles"]):
                return
            current["chosen"].append(index)
        task = current["task"]
        done = len(current["chosen"]) == practice_tasks.build_length(task.payload)
        bot.edit_message_text(
            _build_text(current),
            chat_id=chat_id,
            message_id=call.message.message_id,
            reply_markup=None if done else _build_markup(current),
        )
        if done:
            chosen = [current["tiles"][i] for i in current["chosen"]]
            correct = practice_tasks.check_build(chosen, task.payload)
            _grade(chat_id, correct, _ANSWER_TEXT[BUILD](task.payload))

    # --- 🎧 dictation ------------------------------------------------------

    def _send_dictation_audio(chat_id: int, task, slow: bool = False) -> bool:
        audio = tts.synthesize_speech(task.payload["en"], slow=slow)
        if audio is None:
            return False
        buffer = io.BytesIO(audio)
        buffer.name = "dictation.mp3"
        bot.send_audio(chat_id, buffer, title=t('🎧 Диктант'))  # not the sentence: it is the answer
        return True

    def _render_dictation(chat_id: int, task, current: dict) -> None:
        tid = task.id
        sent = bot.send_message(
            chat_id,
            t('{current}🎧 Прослухай і напиши речення англійською:', current=current['head']) + menu.hint(),
            reply_markup=_markup(
                [[(t('🔁 Ще раз'), f"pr:say:{tid}:n"), (t('🐢 Повільніше'), f"pr:say:{tid}:s")], [(t(SKIP_LABEL), f"pr:skip:{tid}")]]
            ),
        )
        if not _send_dictation_audio(chat_id, task):
            _drop_dictation(chat_id)
            return
        bot.register_next_step_handler(sent, _handle_dictation_text)

    def _drop_dictation(chat_id: int) -> None:
        """The speech service is down: dictation leaves this run (the other
        types go on); a run of dictation alone ends."""
        run = state()
        run["current"] = None
        run["modes"] = [m for m in run["modes"] if m != DICTATION]
        run["tasks"][run["index"] :] = [t for t in run["tasks"][run["index"] :] if t.mode != DICTATION]
        if run["modes"]:
            bot.send_message(chat_id, t('Сервіс озвучки зараз недоступний — диктант пропускаю, решта завдань далі.'))
            _send_task(chat_id)
            return
        _active.pop(user_id, None)
        bot.send_message(
            chat_id,
            t('Сервіс озвучки зараз недоступний, тож диктант не працює. Спробуй пізніше.'),
            reply_markup=menu.keyboard(menu.PRACTICE_MENU),
        )
        if run["index"]:
            _send_summary(chat_id, run, markup=None)

    def _say_again(call, task_id: int, slow: bool) -> None:
        chat_id = call.message.chat.id
        current = _current(chat_id, task_id)
        if current is not None and not _send_dictation_audio(chat_id, current["task"], slow=slow):
            bot.send_message(chat_id, t('Не вдалося озвучити, спробуй ще раз.'))

    @guarded
    def _handle_dictation_text(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            menu.dispatch(nav, message.chat.id)
            return
        current = state().get("current")
        if current is None or current["task"].mode != DICTATION:
            return  # stray answer left over from a finished round
        task = current["task"]
        answer = (message.text or "").strip()
        if practice_tasks.check_dictation(answer, task.payload):
            _grade(message.chat.id, True, _ANSWER_TEXT[DICTATION](task.payload))
            return
        misses = practice_tasks.dictation_misses(answer, task.payload)
        feedback = t('Твоя відповідь: {answer}\nПравильно: ', answer=answer) + _ANSWER_TEXT[DICTATION](task.payload)
        if misses:
            feedback += t('\n\nНе так: ') + ", ".join(misses)
        _grade(
            message.chat.id,
            False,
            feedback,
            markup=keyboards.single_button(t('✏️ Це автокорекція — зарахувати'), f"pr:ok:{task.id}"),
        )

    def _accept_autocorrect(chat_id: int, task_id: int) -> None:
        answers = _last_answers.get(user_id, {})
        run = state()
        if task_id not in answers or (run and task_id not in run.get("wrong", [])):
            bot.send_message(chat_id, t('Це завдання вже опрацьоване.'))
            return
        repo.accept_after_all(user_id, task_id, answers.pop(task_id))
        if run:
            run["wrong"].remove(task_id)
            run["correct"] += 1
        bot.send_message(chat_id, t('Зараховано ✅'))

    # --- 🔍 find the error -------------------------------------------------

    def _render_find_error(chat_id: int, task, current: dict) -> None:
        tid = task.id
        buttons = [(w, f"pr:e:{tid}:{i}") for i, w in enumerate(practice_tasks.error_words(task.payload))]
        bot.send_message(
            chat_id,
            t('{current}🔍 У реченні одна помилка. Натисни слово з помилкою:\n\n{payload}', current=current['head'], payload=task.payload['sentence']),
            reply_markup=_markup([*_chunks(buttons, 4), [(t(SKIP_LABEL), f"pr:skip:{tid}")]]),
        )

    def _tap_error_word(call, task_id: int, index: int) -> None:
        chat_id = call.message.chat.id
        current = _current(chat_id, task_id)
        if current is None or "options" in current:
            return
        task = current["task"]
        words = practice_tasks.error_words(task.payload)
        if index >= len(words):
            return
        if index != practice_tasks.error_index(task.payload):
            _close_question(call, t('Ти обрав: «{words}»', words=words[index]))
            _grade(chat_id, False, t('Помилка не в «{words}».\n\n', words=words[index]) + _ANSWER_TEXT[FIND_ERROR](task.payload))
            return
        current["options"] = practice_tasks.shuffled_options(task.payload)
        buttons = [(practice_tasks.option_label(o), f"pr:e2:{task_id}:{i}") for i, o in enumerate(current["options"])]
        bot.edit_message_text(
            t('{current}🔍 {payload}\n\n✅ Так, помилка в «{payload2}». Як має бути?', current=current['head'], payload=task.payload['sentence'], payload2=task.payload['error']),
            chat_id=chat_id,
            message_id=call.message.message_id,
            reply_markup=_markup([buttons, [(t(SKIP_LABEL), f"pr:skip:{task_id}")]]),
        )

    def _pick_correction(call, task_id: int, index: int) -> None:
        chat_id = call.message.chat.id
        current = _current(chat_id, task_id)
        if current is None or "options" not in current or index >= len(current["options"]):
            return
        chosen = current["options"][index]
        task = current["task"]
        _close_question(call, t('Твоя відповідь: {label}', label=practice_tasks.option_label(chosen)))
        _grade(chat_id, chosen == task.payload["answer"], _ANSWER_TEXT[FIND_ERROR](task.payload))

    # --- option tasks: definition, collocation, dialogue, blitz (in a round) -

    def _option_prompt(task) -> str:
        p = task.payload
        if task.mode == DEFINITION:
            return t('💡 Яке слово має таке визначення?\n\n“{p}”', p=p['definition'])
        if task.mode == COLLOCATION:
            return t('🤝 Яке слово тут підходить?\n\n{p}', p=p['sentence'])
        if task.mode == DIALOGUE:
            return f"💬 {p['situation']}\n\n" + "\n".join(p["lines"]) + t('\n\nЯка репліка найдоречніша?')
        return f"⚡ {p['q']}"

    def _render_options(chat_id: int, task, current: dict) -> None:
        options = practice_tasks.shuffled_options(task.payload)
        current["options"] = options
        text = current["head"] + _option_prompt(task)
        if task.mode == DIALOGUE:
            # Whole replies are too long for buttons: listed in the text, buttons are their numbers.
            text += "\n\n" + "\n".join(f"{i + 1}) {o}" for i, o in enumerate(options))
            rows = [[(str(i + 1), f"pr:o:{task.id}:{i}") for i in range(len(options))]]
        else:
            rows = _chunks([(o, f"pr:o:{task.id}:{i}") for i, o in enumerate(options)], 2)
        rows.append([(t(SKIP_LABEL), f"pr:skip:{task.id}")])
        bot.send_message(chat_id, text, reply_markup=_markup(rows))

    def _pick_option(call, task_id: int, index: int) -> None:
        if state().get("kind") == "blitz":
            _answer_blitz(call, task_id, index)
            return
        chat_id = call.message.chat.id
        current = _current(chat_id, task_id)
        if current is None or "options" not in current or index >= len(current["options"]):
            return
        chosen = current["options"][index]
        task = current["task"]
        _close_question(call, t('Твоя відповідь: {chosen}', chosen=chosen))
        _grade(chat_id, chosen == task.payload["answer"], _ANSWER_TEXT[task.mode](task.payload))

    # ------------------------------------------------------------------
    # ⚡ blitz: as many questions as possible in BLITZ_SECONDS
    # ------------------------------------------------------------------

    def _start_blitz(chat_id: int) -> None:
        _end_run(chat_id)
        batch = _fetch(chat_id, BLITZ, BLITZ_BATCH, set())
        if not batch:
            bot.send_message(chat_id, t('Не вдалося підготувати питання, спробуй ще раз за хвилину.'))
            return
        _active[user_id] = {
            "kind": "blitz",
            "tasks": batch,
            "index": 0,
            "score": 0,
            "streak": 0,
            "correct": 0,
            "answered": 0,
            "deadline": None,
            "timer": None,
            "finished": False,
            "lock": threading.Lock(),
            "current": None,
        }
        best = repo.get_stats(user_id).blitz_best
        bot.send_message(
            chat_id,
            t('⚡ Бліц {SECONDS} секунд\n\nВідповідай якомога швидше. Серія правильних відповідей дає множник: 3 поспіль — ×2 очки, 6 поспіль — ×3. Помилка обнуляє серію.\n\nТвій рекорд: {best}.', SECONDS=BLITZ_SECONDS, best=best),
            reply_markup=menu.keyboard(menu.PRACTICE_RUN_MENU),
        )
        bot.send_message(chat_id, t('Готовий?'), reply_markup=keyboards.single_button(t('▶️ Старт'), "pr:bz:go"))

    def _go_blitz(call) -> None:
        chat_id = call.message.chat.id
        run = state()
        if run.get("kind") != "blitz" or run["deadline"] is not None:
            return
        bot.edit_message_text(t('Поїхали! ⏱'), chat_id=chat_id, message_id=call.message.message_id)
        run["deadline"] = time.monotonic() + BLITZ_SECONDS
        run["timer"] = _start_timer(BLITZ_SECONDS, lambda: _finish_blitz(chat_id, run))
        _send_blitz_question(chat_id)

    def _send_blitz_question(chat_id: int) -> None:
        run = state()
        if run["index"] >= len(run["tasks"]):
            run["tasks"] += _fetch(chat_id, BLITZ, BLITZ_BATCH, {t.id for t in run["tasks"]})
        task = run["tasks"][run["index"]]
        options = practice_tasks.shuffled_options(task.payload)
        run["current"] = {"task": task, "options": options}
        left = max(0, round(run["deadline"] - time.monotonic()))
        multiplier = _blitz_multiplier(run["streak"])
        streak = t(' · серія {run}', run=run['streak']) + (f" (×{multiplier})" if multiplier > 1 else "") if run["streak"] else ""
        bot.send_message(
            chat_id,
            t('⏱ {left} с · очки: {run}{streak}\n\n{payload}', left=left, run=run['score'], streak=streak, payload=task.payload['q']),
            reply_markup=_markup(_chunks([(o, f"pr:o:{task.id}:{i}") for i, o in enumerate(options)], 2)),
        )

    def _answer_blitz(call, task_id: int, index: int) -> None:
        chat_id = call.message.chat.id
        run = state()
        with run["lock"]:
            if run["finished"] or run["deadline"] is None:
                return
            current = run["current"]
            if current is None or current["task"].id != task_id or index >= len(current["options"]):
                return
            if time.monotonic() > run["deadline"]:
                _close_question(call, t('⏱ Не встиг'))
                _finish_blitz_locked(chat_id, run)
                return
            task = current["task"]
            correct = current["options"][index] == task.payload["answer"]
            repo.record_answer(user_id, task.id, correct, clock.now())
            ctx.record_activity(chat_id)
            run["answered"] += 1
            if correct:
                run["streak"] += 1
                points = _blitz_multiplier(run["streak"])
                run["score"] += points
                run["correct"] += 1
                _close_question(call, f"✅ +{points}")
            else:
                run["streak"] = 0
                _close_question(call, t('❌ {current} → правильно: {payload}', current=current['options'][index], payload=task.payload['answer']))
            run["index"] += 1
            _send_blitz_question(chat_id)

    def _finish_blitz(chat_id: int, run: dict) -> None:
        """Timer thread: time is up while a question is on screen."""
        with run["lock"]:
            _finish_blitz_locked(chat_id, run)

    def _finish_blitz_locked(chat_id: int, run: dict) -> None:
        if run["finished"] or _active.get(user_id) is not run:
            return
        run["finished"] = True
        if run["timer"]:
            run["timer"].cancel()
        _active.pop(user_id, None)
        best, is_record = repo.record_blitz(user_id, run["score"], clock.now())
        lines = [
            t('⏱ Час вийшов!'),
            t('Очки: {run}', run=run['score']),
            t('Правильних відповідей: {run} з {run2}', run=run['correct'], run2=run['answered']),
            t('🏆 Новий рекорд!') if is_record else t('Рекорд: {best}', best=best),
        ]
        if run["correct"] < run["answered"]:
            lines.append(t('Питання з помилками — у «🔁 Робота над помилками».'))
        bot.send_message(chat_id, "\n".join(lines), reply_markup=menu.keyboard(menu.PRACTICE_MENU))

    # ------------------------------------------------------------------
    # per-type rendering and "the right answer" text
    # ------------------------------------------------------------------

    def _answer_build(p: dict) -> str:
        return f"{p['en']}\n" + t("🇺🇦 ") + p['uk']

    def _answer_dictation(p: dict) -> str:
        return f"{p['en']}\n" + t("🇺🇦 ") + p['uk']

    def _answer_find_error(p: dict) -> str:
        if p["answer"] == practice_tasks.REMOVE_WORD:
            fix = t('«{p}» — зайве слово', p=p['error'])
        else:
            fix = f"«{p['error']}» → «{p['answer']}»"
        return (
            t('Помилка: {fix}\n\n{sentence}\n🇺🇦 {p}\n\n💡 {p2}', fix=fix, sentence=practice_tasks.corrected_sentence(p), p=p['uk'], p2=p['explanation'])
        )

    def _answer_definition(p: dict) -> str:
        text = f"{p['answer']} — {p['uk']}"
        return text + (f"\n\n{p['example']}" if p.get("example") else "")

    def _answer_collocation(p: dict) -> str:
        filled = p["sentence"].replace("___", p["answer"].upper(), 1)
        return f"{filled}\n\n{p['phrase']} — {p['uk']}"

    def _answer_dialogue(p: dict) -> str:
        return t('Найдоречніше: {p}\n\n💡 {p2}', p=p['answer'], p2=p['explanation'])

    def _answer_blitz_question(p: dict) -> str:
        return t('Правильно: {p}', p=p['answer'])

    _RENDERERS = {
        BUILD: _render_build,
        DICTATION: _render_dictation,
        FIND_ERROR: _render_find_error,
        DEFINITION: _render_options,
        COLLOCATION: _render_options,
        DIALOGUE: _render_options,
        BLITZ: _render_options,
    }
    _ANSWER_TEXT = {
        BUILD: _answer_build,
        DICTATION: _answer_dictation,
        FIND_ERROR: _answer_find_error,
        DEFINITION: _answer_definition,
        COLLOCATION: _answer_collocation,
        DIALOGUE: _answer_dialogue,
        BLITZ: _answer_blitz_question,
    }

    # ------------------------------------------------------------------
    # callback routing
    # ------------------------------------------------------------------

    @bot.callback_query_handler(func=lambda c: c.data.startswith("pr:"))
    @guarded
    def handle_practice_callback(call) -> None:
        bot.answer_callback_query(call.id)
        parts = call.data.split(":")
        action = parts[1]
        chat_id = call.message.chat.id

        if action == "mx":
            if parts[2] == "t":
                _toggle_mix(call, parts[3])
            else:
                _play_mix(chat_id, all_modes=parts[2] == "all")
        elif action == "bz":
            _go_blitz(call)
        elif action == "b":
            _tap_build(call, int(parts[2]), parts[3])
        elif action == "e":
            _tap_error_word(call, int(parts[2]), int(parts[3]))
        elif action == "e2":
            _pick_correction(call, int(parts[2]), int(parts[3]))
        elif action == "o":
            _pick_option(call, int(parts[2]), int(parts[3]))
        elif action == "say":
            _say_again(call, int(parts[2]), slow=parts[3] == "s")
        elif action == "skip":
            _skip(chat_id, int(parts[2]))
        elif action == "ok":
            _accept_autocorrect(chat_id, int(parts[2]))

    actions = {
        "practice": _show_practice_menu,
        menu.PRACTICE_MIX_ACTION: _show_mix_picker,
        menu.practice_action(BLITZ): _start_blitz,
    }
    for mode in PRACTICE_MODES:
        if mode.key != BLITZ:
            actions[menu.practice_action(mode.key)] = lambda chat_id, key=mode.key: _start_round(chat_id, [key], mix=False)
    return actions
