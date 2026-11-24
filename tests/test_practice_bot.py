"""End-to-end tests of "🎯 Тренування" through the real Telegram wiring
(see tests/test_bot_integration.py for how the bot is driven)."""

import pytest

from core.practice import tasks as practice_tasks
from core.practice.modes import BLITZ, BUILD, DEFINITION, DIALOGUE, DICTATION, FIND_ERROR, MISTAKES, PRACTICE_MODES
from interfaces.telegram import menu
from interfaces.telegram.handlers import practice as practice_handler
from tests.test_bot_integration import live_bot, make_callback_update, make_message_update  # noqa: F401

LABELS = {m.key: m.label for m in PRACTICE_MODES}


@pytest.fixture(autouse=True)
def _clean_state():
    practice_handler._active.clear()
    practice_handler._mix_choice.clear()
    practice_handler._last_answers.clear()
    yield
    for run in practice_handler._active.values():
        if run.get("timer"):
            run["timer"].cancel()
    practice_handler._active.clear()


def _run(ctx):
    return practice_handler._active.get(ctx.user.id)


def _current(ctx):
    return _run(ctx)["current"]


def _reply_keyboard(message):
    markup = message["kwargs"].get("reply_markup")
    return [[b["text"] for b in row] for row in markup.keyboard] if markup and hasattr(markup, "keyboard") else None


def _answer_current(bot, ctx, correct: bool = True):
    """Answers the task on screen through its buttons / a text message."""
    current = _current(ctx)
    task = current["task"]
    p = task.payload
    if task.mode == BUILD:
        target = practice_tasks.words(p["en"])
        target[0] = target[0] if target[0] == "I" else target[0][:1].lower() + target[0][1:]
        if not correct:
            target = list(reversed(target))
        used = set()
        for word in target:
            index = next(i for i, t in enumerate(current["tiles"]) if t == word and i not in used)
            used.add(index)
            bot.process_new_updates([make_callback_update(f"pr:b:{task.id}:{index}")])
    elif task.mode == DICTATION:
        bot.process_new_updates([make_message_update(p["en"] if correct else "something else entirely")])
    elif task.mode == FIND_ERROR:
        index = practice_tasks.error_index(p)
        bot.process_new_updates([make_callback_update(f"pr:e:{task.id}:{index}")])
        options = _current(ctx)["options"]
        choice = options.index(p["answer"]) if correct else next(i for i, o in enumerate(options) if o != p["answer"])
        bot.process_new_updates([make_callback_update(f"pr:e2:{task.id}:{choice}")])
    else:
        options = current["options"]
        choice = options.index(p["answer"]) if correct else next(i for i, o in enumerate(options) if o != p["answer"])
        bot.process_new_updates([make_callback_update(f"pr:o:{task.id}:{choice}")])


@pytest.fixture
def no_audio(monkeypatch):
    monkeypatch.setattr("core.common.tts.synthesize_speech", lambda text, lang="en", slow=False: b"MP3")


def test_practice_menu_has_mix_on_top_and_the_eight_modes_in_two_columns(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("🎯 Тренування")])
    keyboard = _reply_keyboard(sent[-1])
    assert keyboard[0] == [menu.PRACTICE_MIX_LABEL]
    assert keyboard[1:5] == [[m.label for m in PRACTICE_MODES[i : i + 2]] for i in range(0, 8, 2)]
    assert keyboard[-1] == [menu.BACK_TO_MAIN_LABEL]


def test_a_mode_run_is_endless_and_shows_a_summary_when_left(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update(LABELS[DEFINITION])])
    assert {t.mode for t in _run(ctx)["tasks"]} == {DEFINITION}
    assert _reply_keyboard(sent[-2]) == [[menu.BACK_TO_PRACTICE_LABEL, menu.BACK_TO_MAIN_LABEL]]

    # well past one batch: more tasks keep coming, none repeated
    for _ in range(practice_handler.BATCH_SIZE * 2 + 3):
        _answer_current(bot, ctx)
    run = _run(ctx)
    assert run is not None and run["correct"] == practice_handler.BATCH_SIZE * 2 + 3
    assert len({t.id for t in run["tasks"]}) == len(run["tasks"])
    assert {t.mode for t in run["tasks"]} == {DEFINITION}
    assert ctx.practice_repo.get_stats(ctx.user.id).rounds_played == 0

    bot.process_new_updates([make_message_update(menu.BACK_TO_PRACTICE_LABEL)])
    assert _run(ctx) is None
    summary = next(m["text"] for m in sent if m["text"].startswith("🏁"))
    assert "Відповідей: 23, правильно: 23" in summary
    assert _reply_keyboard(sent[-1])[0] == [menu.PRACTICE_MIX_LABEL]  # then the practice menu
    assert ctx.practice_repo.get_stats(ctx.user.id).rounds_played == 1


def test_leaving_before_answering_anything_shows_no_summary(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update(LABELS[DEFINITION])])
    bot.process_new_updates([make_message_update(menu.BACK_TO_MAIN_LABEL)])
    assert _run(ctx) is None
    assert not any(m["text"].startswith("🏁") for m in sent)
    assert ctx.practice_repo.get_stats(ctx.user.id).rounds_played == 0


@pytest.mark.parametrize("mode", [BUILD, FIND_ERROR, DIALOGUE, DICTATION])
def test_each_task_type_can_be_answered_right_and_wrong(live_bot, no_audio, mode):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update(LABELS[mode])])
    _answer_current(bot, ctx, correct=True)
    assert any(m["text"].startswith("✅ Правильно") for m in sent)
    _answer_current(bot, ctx, correct=False)
    assert sent[-2]["text"].startswith("❌") or any(m["text"].startswith("❌") for m in sent[-4:])
    assert _run(ctx)["correct"] == 1 and len(_run(ctx)["wrong"]) == 1
    assert ctx.practice_repo.count_mistakes(ctx.user.id) == 1


def test_build_erase_and_skip(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update(LABELS[BUILD])])
    task = _current(ctx)["task"]
    bot.process_new_updates([make_callback_update(f"pr:b:{task.id}:0")])
    assert _current(ctx)["chosen"] == [0]
    bot.process_new_updates([make_callback_update(f"pr:b:{task.id}:x")])
    assert _current(ctx)["chosen"] == []
    bot.process_new_updates([make_callback_update(f"pr:skip:{task.id}")])
    assert any(task.payload["en"] in (m["text"] or "") for m in sent)
    assert _run(ctx)["index"] == 1
    # a tap on the old question is stale now
    bot.process_new_updates([make_callback_update(f"pr:b:{task.id}:1")])
    assert sent[-1]["text"] == "Це завдання вже неактуальне."


def test_dictation_sends_audio_and_autocorrect_can_accept_a_wrong_answer(live_bot, no_audio):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update(LABELS[DICTATION])])
    assert len(bot.sent_voice) == 1
    assert bot.sent_voice[0]["kwargs"]["caption"] is None  # a caption would give the sentence away
    task = _current(ctx)["task"]
    bot.process_new_updates([make_callback_update(f"pr:say:{task.id}:s")])
    assert len(bot.sent_voice) == 2
    bot.process_new_updates([make_callback_update(f"pr:say:{task.id}:s")])  # double tap
    assert len(bot.sent_voice) == 2
    assert bot.sent_audio == []

    _answer_current(bot, ctx, correct=False)
    assert ctx.practice_repo.count_mistakes(ctx.user.id) == 1
    bot.process_new_updates([make_callback_update(f"pr:ok:{task.id}")])
    assert "Зараховано" in sent[-1]["text"]
    assert ctx.practice_repo.count_mistakes(ctx.user.id) == 0
    assert _run(ctx)["correct"] == 1


def test_dictation_is_skipped_when_speech_fails(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr("core.common.tts.synthesize_speech", lambda text, lang="en", slow=False: None)
    bot.process_new_updates([make_message_update(LABELS[DICTATION])])
    # a dictation-only run ends at once, nothing is recorded as a mistake
    assert _run(ctx) is None
    assert "недоступний" in sent[-1]["text"]
    assert ctx.practice_repo.count_mistakes(ctx.user.id) == 0


def test_mix_goes_on_without_dictation_when_speech_fails(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr("core.common.tts.synthesize_speech", lambda text, lang="en", slow=False: None)
    bot.process_new_updates([make_message_update(menu.PRACTICE_MIX_LABEL)])
    bot.process_new_updates([make_callback_update(f"pr:mx:t:{DICTATION}")])
    bot.process_new_updates([make_callback_update(f"pr:mx:t:{DEFINITION}")])
    bot.process_new_updates([make_callback_update("pr:mx:go")])
    for _ in range(practice_handler.BATCH_SIZE + 2):
        _answer_current(bot, ctx)
    run = _run(ctx)
    assert run["modes"] == [DEFINITION]
    assert _current(ctx)["task"].mode == DEFINITION


def test_mix_checklist_toggles_modes_and_plays_only_the_chosen_ones(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update(menu.PRACTICE_MIX_LABEL)])
    buttons = [b.callback_data for row in sent[-1]["kwargs"]["reply_markup"].keyboard for b in row]
    assert buttons == [f"pr:mx:t:{m.key}" for m in PRACTICE_MODES] + ["pr:mx:go", "pr:mx:all"]

    bot.process_new_updates([make_callback_update("pr:mx:go")])
    assert "хоча б один" in sent[-1]["text"]

    bot.process_new_updates([make_callback_update(f"pr:mx:t:{BUILD}")])
    bot.process_new_updates([make_callback_update(f"pr:mx:t:{DEFINITION}")])
    bot.process_new_updates([make_callback_update(f"pr:mx:t:{BLITZ}")])
    bot.process_new_updates([make_callback_update(f"pr:mx:t:{BLITZ}")])  # unticked again
    labels = [b.text for row in edits[-1]["kwargs"]["reply_markup"].keyboard for b in row]
    assert f"✅ {LABELS[BUILD]}" in labels and f"⬜ {LABELS[BLITZ]}" in labels

    bot.process_new_updates([make_callback_update("pr:mx:go")])
    run = _run(ctx)
    assert run["mix"] is True
    assert {t.mode for t in run["tasks"]} == {BUILD, DEFINITION}
    assert len(run["tasks"]) == practice_handler.BATCH_SIZE


def test_mix_play_all_uses_every_type(live_bot, no_audio):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update(menu.PRACTICE_MIX_LABEL)])
    bot.process_new_updates([make_callback_update("pr:mx:all")])
    run = _run(ctx)
    assert len(run["tasks"]) == practice_handler.BATCH_SIZE
    # 10 slots over 8 types; the empty mistakes list gives its slot to the others
    assert len({t.mode for t in run["tasks"]}) == 7
    for _ in range(practice_handler.BATCH_SIZE * 2):
        _answer_current(bot, ctx)
    assert _run(ctx)["correct"] == practice_handler.BATCH_SIZE * 2


def test_mistakes_mode_replays_wrong_tasks_until_they_run_out(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update(LABELS[MISTAKES])])
    assert "порожньо" in sent[-1]["text"]
    assert _run(ctx) is None

    bot.process_new_updates([make_message_update(LABELS[DEFINITION])])
    wrong_task = _current(ctx)["task"]
    _answer_current(bot, ctx, correct=False)
    bot.process_new_updates([make_message_update(menu.BACK_TO_PRACTICE_LABEL)])
    assert _run(ctx) is None

    bot.process_new_updates([make_message_update(LABELS[MISTAKES])])
    assert [t.id for t in _run(ctx)["tasks"]] == [wrong_task.id]
    _answer_current(bot, ctx)
    # each mistake comes once per run; when they run out, the run ends by itself
    assert _run(ctx) is None
    assert "закінчилися" in sent[-2]["text"] and sent[-1]["text"].startswith("🏁")
    assert _reply_keyboard(sent[-1])[0] == [menu.PRACTICE_MIX_LABEL]
    assert ctx.practice_repo.count_mistakes(ctx.user.id) == 1  # one correct answer is not enough yet
    bot.process_new_updates([make_message_update(LABELS[MISTAKES])])
    _answer_current(bot, ctx)
    assert ctx.practice_repo.count_mistakes(ctx.user.id) == 0


def test_leaving_through_the_main_menu_drops_the_round(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update(LABELS[DEFINITION])])
    assert _run(ctx) is not None
    bot.process_new_updates([make_message_update(menu.BACK_TO_MAIN_LABEL)])
    assert _run(ctx) is None


def test_blitz_scores_with_a_streak_multiplier_and_stops_at_the_deadline(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    timers = []

    class FakeTimer:
        def __init__(self, seconds, callback):
            self.callback = callback
            self.cancelled = False

        def cancel(self):
            self.cancelled = True

    def start_timer(seconds, callback):
        timers.append(FakeTimer(seconds, callback))
        return timers[-1]

    now = [1000.0]
    monkeypatch.setattr(practice_handler, "_start_timer", start_timer)
    monkeypatch.setattr(practice_handler.time, "monotonic", lambda: now[0])

    bot.process_new_updates([make_message_update(LABELS[BLITZ])])
    assert _run(ctx)["kind"] == "blitz" and _run(ctx)["current"] is None  # waits for "Старт"
    bot.process_new_updates([make_callback_update("pr:bz:go")])
    assert len(timers) == 1

    for _ in range(4):
        _answer_current(bot, ctx)
    _answer_current(bot, ctx, correct=False)
    _answer_current(bot, ctx)
    run = _run(ctx)
    assert run["score"] == 1 + 1 + 2 + 2 + 1  # ×2 from the 3rd correct in a row, reset by the mistake
    assert run["answered"] == 6 and run["correct"] == 5

    now[0] += practice_handler.BLITZ_SECONDS + 1
    _answer_current(bot, ctx)  # too late: does not count, ends the blitz
    assert _run(ctx) is None
    assert "Очки: 7" in sent[-1]["text"] and "Новий рекорд" in sent[-1]["text"]
    assert timers[0].cancelled
    stats = ctx.practice_repo.get_stats(ctx.user.id)
    assert stats.blitz_best == 7 and stats.mistakes == 1


def test_blitz_timer_ends_it_on_its_own(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    timers = []
    monkeypatch.setattr(practice_handler, "_start_timer", lambda s, cb: timers.append(cb) or None)
    bot.process_new_updates([make_message_update(LABELS[BLITZ])])
    bot.process_new_updates([make_callback_update("pr:bz:go")])
    timers[0]()
    assert _run(ctx) is None
    assert "Час вийшов" in sent[-1]["text"]
