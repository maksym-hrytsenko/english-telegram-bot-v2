"""End-to-end smoke tests that drive the REAL Telegram wiring (command
routing, callback-prefix routing, next-step-handler chains) through
telebot's own `process_new_updates`, instead of calling handler functions
directly. Only the network-facing bot methods are stubbed out; everything
else (DB, SRS, session/exercise logic) runs for real against a temp SQLite
file, with FakeProvider standing in for the Claude API. This is what proves
the bot works end-to-end before a real TELEGRAM_BOT_TOKEN exists ("test mode").
"""

import itertools
import json
from datetime import timedelta

import pytest
import telebot

import config
from core.common import clock
from core.common.ai.fake_provider import FakeProvider
from core.common.ai.provider import WORD_OK, WORD_TYPO, AIGenerationError, WordCheck, WordSuggestion
from core.vocab import exercises as vocab_exercises
from core.vocab import session as vocab_session
from core.vocab import study_modes
from interfaces.telegram.bot import build_context, register_all_handlers
from interfaces.telegram.handlers import grammar as grammar_handler
from core.grammar import exercises as grammar_exercises
from interfaces.telegram import menu

TEST_USER_ID = 555555
_counter = itertools.count(1)


def _next_id() -> int:
    return next(_counter)


def make_message_update(text: str):
    return telebot.types.Update.de_json(
        {
            "update_id": _next_id(),
            "message": {
                "message_id": _next_id(),
                "date": 0,
                "chat": {"id": TEST_USER_ID, "type": "private"},
                "from": {"id": TEST_USER_ID, "is_bot": False, "first_name": "Test"},
                "text": text,
            },
        }
    )


def make_callback_update(data: str):
    return telebot.types.Update.de_json(
        {
            "update_id": _next_id(),
            "callback_query": {
                "id": str(_next_id()),
                "from": {"id": TEST_USER_ID, "is_bot": False, "first_name": "Test"},
                "message": {
                    "message_id": _next_id(),
                    "date": 0,
                    "chat": {"id": TEST_USER_ID, "type": "private"},
                    "from": {"id": 999, "is_bot": True, "first_name": "Bot"},
                    "text": "placeholder",
                },
                "chat_instance": "1",
                "data": data,
            },
        }
    )


@pytest.fixture
def live_bot(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ALLOWED_TELEGRAM_USER_ID", TEST_USER_ID)
    bot = telebot.TeleBot("123456:TEST-TOKEN", parse_mode=None, threaded=False)

    sent = []
    edits = []
    answered = []

    def fake_send_message(chat_id, text=None, **kwargs):
        sent.append({"chat_id": chat_id, "text": text, "kwargs": kwargs})
        return telebot.types.Message.de_json(
            {
                "message_id": _next_id(),
                "date": 0,
                "chat": {"id": chat_id, "type": "private"},
                "from": {"id": 999, "is_bot": True, "first_name": "Bot"},
                "text": text or "",
            }
        )

    def fake_edit_message_text(text, **kwargs):
        edits.append({"text": text, "kwargs": kwargs})

    def fake_answer_callback_query(callback_query_id, *args, **kwargs):
        answered.append(callback_query_id)

    bot.sent_audio = []
    bot.sent_voice = []
    bot.deleted = []

    def fake_delete_message(chat_id, message_id, *args, **kwargs):
        bot.deleted.append(message_id)

    bot.delete_message = fake_delete_message

    def fake_send_audio(chat_id, audio, **kwargs):
        bot.sent_audio.append({"chat_id": chat_id, "audio": audio, "kwargs": kwargs})

    def fake_send_voice(chat_id, voice, **kwargs):
        bot.sent_voice.append({"chat_id": chat_id, "voice": voice, "kwargs": kwargs})

    bot.send_message = fake_send_message
    bot.edit_message_text = fake_edit_message_text
    bot.answer_callback_query = fake_answer_callback_query
    bot.send_audio = fake_send_audio
    bot.send_voice = fake_send_voice

    ctx = build_context(bot, db_path=str(tmp_path / "integration.db"), provider=FakeProvider())
    # an existing (Ukrainian) user; the first-start language choice has its own tests
    ctx.set_language("uk")
    register_all_handlers(ctx)

    return bot, ctx, sent, edits, answered


def test_start_help_and_stats_do_not_crash(live_bot):
    bot, ctx, sent, edits, answered = live_bot

    bot.process_new_updates([make_message_update("/start")])
    assert any("/today" in m["text"] for m in sent)

    sent.clear()
    bot.process_new_updates([make_message_update("/stats")])
    assert len(sent) == 1
    assert "Статистика" in sent[0]["text"]


def test_unauthorized_user_is_ignored_but_told_their_id(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr(config, "ALLOWED_TELEGRAM_USER_ID", None)

    sent.clear()
    bot.process_new_updates([make_message_update("/today")])
    assert len(sent) == 1
    assert str(TEST_USER_ID) in sent[0]["text"]


def test_today_full_session_flow_updates_srs(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for i in range(6):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")

    sent.clear()
    bot.process_new_updates([make_message_update("/today")])
    assert len(sent) == 2  # the pack + the words menu
    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:full_cycle")])
    assert len(sent) == 1  # first flashcard

    session = ctx.vocab_repo.get_session_by_date(ctx.user.id, clock.today())
    word_ids = session.all_word_ids
    assert len(word_ids) == 6  # no learned words yet, so the pack is just the 6 new ones

    # flashcards: reveal (edit) then advance (new message), for every word
    for i in range(6):
        edits.clear()
        bot.process_new_updates([make_callback_update(f"v:fc:show:{i}")])
        assert len(edits) == 1
        sent.clear()
        bot.process_new_updates([make_callback_update(f"v:fc:next:{i}")])
        assert len(sent) == 1  # next flashcard, or first MC question after the last one

    # multiple choice: always answer correctly using the cached options
    words = ctx.vocab_repo.get_words_by_ids(word_ids)
    rt = vocab_session.get_runtime(ctx.user.id)
    for i in range(6):
        _, correct_index = rt["mc_options"][i]
        sent.clear()
        bot.process_new_updates([make_callback_update(f"v:mc:{i}:{correct_index}")])
        assert any("Правильно" in m["text"] for m in sent)

    # write the answer: reply with the exact correct translation every time
    for word in words:
        sent.clear()
        bot.process_new_updates([make_message_update(word.translation)])
        assert any("Правильно" in m["text"] for m in sent)

    # sentences: FakeProvider marks it correct iff every target word literally
    # appears in the sentence text
    groups = vocab_exercises.group_words_for_sentences(words)
    for group in groups:
        sentence = "I really like " + " and ".join(w.english for w in group) + " a lot."
        sent.clear()
        bot.process_new_updates([make_message_update(sentence)])
        assert any("✅" in m["text"] for m in sent)

    # last sentence's processing should have kicked off the reading stage
    assert sent[-1]["kwargs"].get("reply_markup") is not None

    sent.clear()
    bot.process_new_updates([make_callback_update("v:read:done")])
    assert any("завершено" in m["text"].lower() for m in sent)

    session_after = ctx.vocab_repo.get_session_by_date(ctx.user.id, clock.today())
    assert session_after.completed_at is not None
    for word in ctx.vocab_repo.get_words_by_ids(word_ids):
        assert word.repetitions == 1
        assert word.status == "learning"
        assert word.due_date is not None

    # starting the full cycle again now offers a free practice repeat instead of restarting
    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:full_cycle")])
    assert len(sent) == 1
    assert "вже пройдено" in sent[0]["text"]


def _sent_texts(sent) -> str:
    return "\n".join(m["text"] or "" for m in sent)


def _grammar_topic(ctx):
    return ctx.grammar_repo.get_topic_by_unit(1)


@pytest.fixture(autouse=True)
def _fresh_grammar_state():
    """The grammar handler keeps the open unit and the exercise run in module-level dicts."""
    grammar_handler._open_units.clear()
    grammar_handler._runtime.clear()
    yield


def _labels(markup) -> list[str]:
    return [button["text"] for row in json.loads(markup.to_json())["keyboard"] for button in row]


def _inline_data(markup) -> list[str]:
    return [button["callback_data"] for row in markup.to_dict()["inline_keyboard"] for button in row]


def test_grammar_entry_shows_the_three_ways_in(live_bot):
    bot, ctx, sent, edits, answered = live_bot

    bot.process_new_updates([make_message_update("📖 Граматика")])
    assert len(sent) == 1
    assert "Вивчено тем: 0 з 145" in sent[0]["text"]
    assert "Далі по програмі: 1. Present continuous" in sent[0]["text"]
    assert _labels(sent[0]["kwargs"]["reply_markup"]) == [
        "▶️ Йти по програмі",
        "📋 Список тем",
        "🔁 Повторення",
        menu.BACK_TO_MAIN_LABEL,
    ]

    sent.clear()
    bot.process_new_updates([make_message_update("▶️ Йти по програмі")])
    assert sent[0]["text"].startswith("📖 *Unit 1*")
    assert _labels(sent[0]["kwargs"]["reply_markup"]) == [
        "📘 Теорія",
        "✏️ Вправи",
        menu.BACK_TO_GRAMMAR_LABEL,
        menu.BACK_TO_MAIN_LABEL,
    ]

    bot.process_new_updates([make_message_update(menu.BACK_TO_GRAMMAR_LABEL)])
    assert "▶️ Йти по програмі" in _labels(sent[-1]["kwargs"]["reply_markup"])
    bot.process_new_updates([make_message_update(menu.BACK_TO_MAIN_LABEL)])
    assert "📖 Граматика" in _labels(sent[-1]["kwargs"]["reply_markup"])


def test_grammar_program_moves_on_after_marking_a_unit_learned(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    _finish_grammar_unit(bot, ctx)
    bot.process_new_updates([make_message_update("▶️ Йти по програмі")])
    bot.process_new_updates([make_message_update("✏️ Вправи")])  # everything answered: the summary
    bot.process_new_updates([make_callback_update("g:done")])
    bot.process_new_updates([make_callback_update("g:done:yes")])
    assert "Далі по програмі: 2. Present simple" in sent[-1]["text"]
    assert _inline_data(sent[-1]["kwargs"]["reply_markup"]) == ["g:prog"]

    sent.clear()
    bot.process_new_updates([make_callback_update("g:prog")])
    assert sent[0]["text"].startswith("📖 *Unit 2*")


def test_grammar_topic_list_marks_statuses_and_pages(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    repo = ctx.grammar_repo
    repo.complete_topic(repo.get_topic_by_unit(1).id, clock.now())
    repo.record_attempt(repo.get_topic_by_unit(2).id, "x", True, clock.now(), exercise_ref="2.1.2")
    repo.add_to_review(repo.get_topic_by_unit(3).id)

    bot.process_new_updates([make_message_update("📋 Список тем")])
    text = sent[-1]["text"]
    assert "вивчено 1 з 145 (сторінка 1/6)" in text
    assert "👉 Далі по програмі: 3." in text  # the review queue goes first
    assert "✅ 1. Present continuous (I am doing)" in text
    assert "▶️ 2. Present simple (I do)" in text
    assert "🔁 3. " in text and "⬜ 4. " in text
    assert "26." not in text
    assert _inline_data(sent[-1]["kwargs"]["reply_markup"]) == ["g:list:1"]

    bot.process_new_updates([make_callback_update("g:list:5")])
    assert "(сторінка 6/6)" in edits[-1]["text"] and "145. " in edits[-1]["text"]
    assert _inline_data(edits[-1]["kwargs"]["reply_markup"]) == ["g:list:4"]


def test_grammar_review_puts_the_unit_first_in_the_program(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    repo = ctx.grammar_repo
    topic = _finish_grammar_unit(bot, ctx)
    repo.complete_topic(topic.id, clock.now())

    bot.process_new_updates([make_message_update("🔁 Повторення")])
    assert "номер теми (1–145)" in sent[-1]["text"]
    bot.process_new_updates([make_message_update("999")])
    assert "від 1 до 145" in sent[-1]["text"]
    bot.process_new_updates([make_message_update("7")])
    assert "Тему 7" in sent[-1]["text"]
    bot.process_new_updates([make_message_update("🔁 Повторення")])
    bot.process_new_updates([make_message_update("1")])  # the latest request goes first
    assert [repo.get_topic(t).order_index for t in repo.review_queue()] == [1, 7]

    sent.clear()
    bot.process_new_updates([make_message_update("▶️ Йти по програмі")])
    assert sent[0]["text"].startswith("📖 *Unit 1*")
    assert "в черзі повторення" in sent[0]["text"]
    # unit 1 was already gone through, so its exercises start over
    bot.process_new_updates([make_message_update("✏️ Вправи")])
    first = repo.get_exercises(topic.id)[0]
    assert first.prompt.split("\n\n")[-1] in sent[-1]["text"]

    # finishing the review takes the unit off the queue; the plan continues with unit 7
    for exercise in repo.get_exercises(topic.id):
        repo.record_attempt(topic.id, exercise.exercise_type, True, clock.now(), exercise_ref=exercise.ref)
    bot.process_new_updates([make_message_update("✏️ Вправи")])
    assert _inline_data(sent[-1]["kwargs"]["reply_markup"])[0] == "g:done"
    assert "Повторення завершено" in json.dumps(sent[-1]["kwargs"]["reply_markup"].to_dict(), ensure_ascii=False)
    bot.process_new_updates([make_callback_update("g:done")])
    bot.process_new_updates([make_callback_update("g:done:yes")])
    assert "Далі по програмі: 7." in sent[-1]["text"]
    assert [repo.get_topic(t).order_index for t in repo.review_queue()] == [7]


def test_grammar_theory_blocks_language_toggle_and_way_to_exercises(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    blocks = ctx.grammar_repo.get_theory(_grammar_topic(ctx).id)

    bot.process_new_updates([make_message_update("📘 Теорія")])
    assert len(sent) == 1
    assert blocks[0].title in sent[0]["text"]
    assert sent[0]["kwargs"]["parse_mode"] == "Markdown"
    assert "g:lang:0:uk" in _inline_data(sent[0]["kwargs"]["reply_markup"])

    bot.process_new_updates([make_callback_update("g:lang:0:uk")])
    assert blocks[0].body_uk in edits[-1]["text"]
    assert "g:lang:0:en" in _inline_data(edits[-1]["kwargs"]["reply_markup"])

    for index in range(1, len(blocks)):
        sent.clear()
        bot.process_new_updates([make_callback_update(f"g:th:{index}")])
        assert blocks[index].body in sent[0]["text"]
    assert "g:ex" in _inline_data(sent[-1]["kwargs"]["reply_markup"])  # last block leads to the exercises


def test_grammar_exercises_whole_unit_with_text_choice_and_skip(live_bot):
    """Works through every exercise of the unit: text answers typed as a
    message, multiple choice via buttons; the first one is skipped and one
    is answered wrong. Every answer is logged against the exercise's ref."""
    bot, ctx, sent, edits, answered = live_bot
    topic = _grammar_topic(ctx)
    exercises = ctx.grammar_repo.get_exercises(topic.id)

    bot.process_new_updates([make_message_update("✏️ Вправи")])
    assert exercises[0].prompt.split("\n\n")[-1] in sent[-1]["text"]

    for i, exercise in enumerate(exercises):
        shown = sent[-1]
        assert exercise.prompt.split("\n\n")[-1] in shown["text"]
        assert shown["kwargs"].get("parse_mode") is None  # plain text: "___" would break Markdown
        sent.clear()
        if i == 0:
            bot.process_new_updates([make_callback_update(f"g:skip:{exercise.ref}")])
            assert sent[0]["text"].startswith("❌")
            assert exercise.answers[0] in sent[0]["text"]
        elif exercise.exercise_type == "multiple_choice":
            bot.process_new_updates([make_callback_update(f"g:mc:{exercise.ref}:{exercise.correct_index}")])
            assert sent[0]["text"].startswith("✅")
        elif exercise.exercise_type == "matching":
            # both columns are shown at once
            assert exercise.items[-1] in shown["text"] and exercise.options[-1] in shown["text"]
            key = grammar_exercises.matching_answer_key(exercise)
            bot.process_new_updates([make_message_update(key.rsplit(" ", 1)[0])])  # one pair short
            assert "Бракує" in sent[0]["text"] and len(sent) == 1
            sent.clear()
            bot.process_new_updates([make_message_update(key)])
            assert sent[0]["text"].startswith("✅")
        elif i == 1:
            bot.process_new_updates([make_message_update("definitely wrong")])
            assert sent[0]["text"].startswith("❌")
            assert "definitely wrong" in sent[0]["text"]
        else:
            bot.process_new_updates([make_message_update(exercise.answers[-1])])
            assert sent[0]["text"].startswith("✅"), (exercise.ref, sent[0]["text"])
        assert len(sent) == 2  # feedback + the next exercise

    assert ctx.grammar_repo.attempted_refs(topic.id) == {e.ref for e in exercises}
    assert ctx.grammar_repo.solved_refs(topic.id) == {e.ref for e in exercises[2:]}
    # all answered: the unit summary with the right and the wrong answers and the choices
    summary = sent[-1]
    assert summary["text"].startswith("📊 Підсумок")
    assert f"Правильно: {len(exercises) - 2} з {len(exercises)}" in summary["text"]
    assert "🤷 не знаю" in summary["text"] and "«definitely wrong»" in summary["text"]
    assert _inline_data(summary["kwargs"]["reply_markup"]) == ["g:done", "g:rep"]


def _finish_grammar_unit(bot, ctx, wrong_refs=()):
    """Answers every exercise of the unit directly through the repository,
    wrong for `wrong_refs`, right otherwise."""
    topic = _grammar_topic(ctx)
    for exercise in ctx.grammar_repo.get_exercises(topic.id):
        ok = exercise.ref not in wrong_refs
        ctx.grammar_repo.record_attempt(
            topic.id, exercise.exercise_type, ok, clock.now(), exercise_ref=exercise.ref, given_answer="given"
        )
    return topic


def test_grammar_mark_learned_asks_for_confirmation_first(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    topic = _finish_grammar_unit(bot, ctx)
    bot.process_new_updates([make_message_update("✏️ Вправи")])

    bot.process_new_updates([make_callback_update("g:done")])
    assert "Ви впевнені" in sent[-1]["text"]
    assert _inline_data(sent[-1]["kwargs"]["reply_markup"]) == ["g:done:yes", "g:done:no"]
    assert ctx.grammar_repo.get_topic(topic.id).status != "completed"  # nothing happens before "Так"

    bot.process_new_updates([make_callback_update("g:done:no")])
    assert "не позначено" in edits[-1]["text"]
    assert ctx.grammar_repo.get_topic(topic.id).status != "completed"


def test_grammar_exercise_has_no_finish_button(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("✏️ Вправи")])
    data = _inline_data(sent[-1]["kwargs"]["reply_markup"])
    assert not any(d in ("g:stop", "g:done") for d in data)


def test_grammar_summary_mark_learned(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    topic = _finish_grammar_unit(bot, ctx)

    bot.process_new_updates([make_message_update("✏️ Вправи")])
    assert sent[-1]["text"].startswith("📊 Підсумок")

    bot.process_new_updates([make_callback_update("g:done")])
    bot.process_new_updates([make_callback_update("g:done:yes")])
    assert "вивчений" in sent[-1]["text"]
    assert ctx.grammar_repo.get_topic(topic.id).status == "completed"

    sent.clear()
    bot.process_new_updates([make_message_update("✏️ Вправи")])
    assert "юніт вивчено" in sent[-1]["text"]
    assert _inline_data(sent[-1]["kwargs"]["reply_markup"]) == ["g:rep"]


def test_grammar_repeat_only_the_mistakes_then_summary_again(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    exercises = ctx.grammar_repo.get_exercises(_grammar_topic(ctx).id)
    text_ones = [e for e in exercises if e.exercise_type in ("fill_blank", "transform")]
    wrong = [text_ones[0].ref, text_ones[3].ref]
    _finish_grammar_unit(bot, ctx, wrong_refs=wrong)

    bot.process_new_updates([make_callback_update("g:rep")])
    assert _inline_data(sent[-1]["kwargs"]["reply_markup"]) == ["g:rep:all", "g:rep:wrong"]
    sent.clear()
    bot.process_new_updates([make_callback_update("g:rep:wrong")])
    assert "2 вправ" in sent[0]["text"]
    assert text_ones[0].prompt.split("\n\n")[-1] in sent[-1]["text"]
    assert "повтор, залишилось 2" in sent[-1]["text"]

    bot.process_new_updates([make_message_update(text_ones[0].answers[0])])
    assert text_ones[3].prompt.split("\n\n")[-1] in sent[-1]["text"]
    sent.clear()
    bot.process_new_updates([make_message_update(text_ones[3].answers[0])])
    assert sent[-1]["text"].startswith("📊 Підсумок")
    assert f"Правильно: {len(exercises)} з {len(exercises)}" in sent[-1]["text"]


def test_grammar_repeat_whole_unit_starts_from_the_first_exercise(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    exercises = ctx.grammar_repo.get_exercises(_grammar_topic(ctx).id)
    _finish_grammar_unit(bot, ctx)

    bot.process_new_updates([make_callback_update("g:rep:all")])
    assert f"{len(exercises)} вправ" in sent[-2]["text"]
    assert exercises[0].prompt.split("\n\n")[-1] in sent[-1]["text"]
    # the repeat survives leaving and coming back
    bot.process_new_updates([make_message_update(menu.BACK_TO_MAIN_LABEL)])
    bot.process_new_updates([make_message_update("📖 Граматика")])
    bot.process_new_updates([make_message_update("▶️ Йти по програмі")])
    assert f"залишилось {len(exercises)}" in sent[-1]["text"]


def test_notify_toggle_and_interval(live_bot):
    bot, ctx, sent, edits, answered = live_bot

    bot.process_new_updates([make_message_update("/notify")])
    assert "увімкнено" in sent[0]["text"]

    edits.clear()
    bot.process_new_updates([make_callback_update("n:toggle")])
    assert "вимкнено" in edits[0]["text"]

    edits.clear()
    bot.process_new_updates([make_callback_update("n:iv")])
    assert "Як часто" in edits[0]["text"]
    labels = [b.text for row in edits[0]["kwargs"]["reply_markup"].keyboard for b in row]
    assert "✅ 3 год" in labels  # current value is marked

    edits.clear()
    bot.process_new_updates([make_callback_update("n:iv:6")])
    assert ctx.notif_repo.get_settings(ctx.user.id).interval_hours == 6
    assert "раз на 6 год" in edits[0]["text"]  # back on the main settings screen


def test_notify_interval_rejects_values_outside_presets(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_callback_update("n:iv:99")])
    assert ctx.notif_repo.get_settings(ctx.user.id).interval_hours == 3


def test_notify_back_returns_to_main_screen(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_callback_update("n:qs")])
    edits.clear()
    bot.process_new_updates([make_callback_update("n:back")])
    assert "🔔 Нотифікації" in edits[0]["text"]


def test_notification_scheduler_tick_sends_and_marks_sent(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ALLOWED_TELEGRAM_USER_ID", TEST_USER_ID)
    bot = telebot.TeleBot("123456:TEST-TOKEN", parse_mode=None, threaded=False)
    sent = []
    bot.send_message = lambda chat_id, text, **kw: sent.append((chat_id, text))

    ctx = build_context(bot, db_path=str(tmp_path / "notif.db"), provider=FakeProvider())
    ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    ctx.notif_repo.get_settings(ctx.user.id)  # ensure the settings row exists
    with ctx.db.connect() as conn:
        # Disable the quiet-hours window so this test doesn't depend on the
        # real wall-clock time it happens to run at.
        conn.execute(
            "UPDATE notification_settings SET quiet_hours_start = 0, quiet_hours_end = 0 WHERE user_id = ?",
            (ctx.user.id,),
        )
        conn.commit()

    from core.notifications.scheduler import NotificationScheduler

    scheduler = NotificationScheduler(bot, ctx.user, ctx.notif_repo, ctx.vocab_repo)
    scheduler._tick()

    assert len(sent) == 1
    assert sent[0][0] == TEST_USER_ID
    assert ctx.notif_repo.get_settings(ctx.user.id).last_sent_at is not None


def test_notification_scheduler_tick_handles_chat_not_found_gracefully(tmp_path, monkeypatch):
    # Telegram refuses to let a bot message a user who has never started a
    # conversation with it ("chat not found") - this must not crash the
    # scheduler thread, and must leave last_sent_at unset so it retries later.
    monkeypatch.setattr(config, "ALLOWED_TELEGRAM_USER_ID", TEST_USER_ID)
    bot = telebot.TeleBot("123456:TEST-TOKEN", parse_mode=None, threaded=False)

    def raise_chat_not_found(chat_id, text, **kw):
        raise telebot.apihelper.ApiTelegramException(
            "sendMessage",
            None,
            {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"},
        )

    bot.send_message = raise_chat_not_found

    ctx = build_context(bot, db_path=str(tmp_path / "notif_error.db"), provider=FakeProvider())
    ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    ctx.notif_repo.get_settings(ctx.user.id)
    with ctx.db.connect() as conn:
        conn.execute(
            "UPDATE notification_settings SET quiet_hours_start = 0, quiet_hours_end = 0 WHERE user_id = ?",
            (ctx.user.id,),
        )
        conn.commit()

    from core.notifications.scheduler import NotificationScheduler

    scheduler = NotificationScheduler(bot, ctx.user, ctx.notif_repo, ctx.vocab_repo)
    scheduler._tick()  # must not raise

    assert ctx.notif_repo.get_settings(ctx.user.id).last_sent_at is None


# ----------------------------------------------------------------------
# persistent menu / navigation escape hatch
# ----------------------------------------------------------------------


def test_start_shows_persistent_menu_keyboard(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("/start")])
    assert len(sent) == 1
    assert isinstance(sent[0]["kwargs"]["reply_markup"], telebot.types.ReplyKeyboardMarkup)


def test_menu_button_navigates_when_nothing_pending(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for i in range(6):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")

    sent.clear()
    bot.process_new_updates([make_message_update("📚 Слова на день")])
    assert any("Слова на день" in m["text"] for m in sent)


def test_menu_button_interrupts_pending_vocab_write_step(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for i in range(6):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")

    bot.process_new_updates([make_message_update("/today")])
    bot.process_new_updates([make_callback_update("v:mode:full_cycle")])
    for i in range(6):
        bot.process_new_updates([make_callback_update(f"v:fc:show:{i}")])
        bot.process_new_updates([make_callback_update(f"v:fc:next:{i}")])
    # now in the write-the-answer stage, a next_step_handler is pending

    sent.clear()
    bot.process_new_updates([make_message_update("🔔 Нагадування")])
    assert any("Нотифікації" in m["text"] for m in sent)


# ----------------------------------------------------------------------
# words of the day: pack + study-mode hub
# ----------------------------------------------------------------------


def _reply_labels(message) -> list[str]:
    markup = message["kwargs"]["reply_markup"]
    assert isinstance(markup, telebot.types.ReplyKeyboardMarkup)
    return [b["text"] if isinstance(b, dict) else b.text for row in markup.keyboard for b in row]


def test_today_shows_pack_and_switches_to_the_words_menu(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    words = [ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}") for i in range(15)]
    for w in words[10:]:
        ctx.vocab_repo.set_learned(w.id, True)

    bot.process_new_updates([make_message_update("/today")])

    assert len(sent) == 2  # the pack, then the words menu
    assert "10 нових + 5 вивчених" in sent[0]["text"]
    assert sent[0]["kwargs"].get("reply_markup") is None  # no inline button - "✅ Пакет вивчено" lives in the words menu
    assert _reply_labels(sent[1]) == [m.label for m in study_modes.STUDY_MODES] + [
        menu.PACK_LEARNED_LABEL,
        menu.WORDS_LEVELS_LABEL,
        "🏠 Головне меню",
    ]


def _callbacks(message) -> list[str]:
    return [b.callback_data for row in message["kwargs"]["reply_markup"].keyboard for b in row]


def _card_word_id(message) -> int:
    """The word_id of a not-yet-revealed card message - the last button
    ("Показати") always carries it, per keyboards.cards_keyboard."""
    return int(_callbacks(message)[-1].rsplit(":", 1)[-1])


def _current_translate_word(ctx, sent):
    """The word a "translate uk -> en" question message is currently asking
    about, read back off its rendered Ukrainian translation."""
    import re

    translation = re.search(r"\*(.+?)\*", sent[-1]["text"]).group(1)
    return ctx.vocab_repo.get_words_by_translation(ctx.user.id, translation)[0]


def test_words_menu_offers_exactly_the_final_modes(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "word", "слово")

    bot.process_new_updates([make_message_update("/today")])

    assert _reply_labels(sent[-1]) == [
        "🃏 Картки",
        "🔗 Пари",
        "✍️ Переклад укр → англ",
        "🧩 Речення з пропуском",
        "🧱 Текст зі словами",  # v1.1
        "✅ Пакет вивчено",
        "🎚 Обрати рівні",  # v1.3: levels of words, changeable while learning
        "🏠 Головне меню",
    ]


def test_tapping_a_mode_in_the_words_menu_opens_it(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "word", "слово")

    sent.clear()
    bot.process_new_updates([make_message_update("🃏 Картки")])
    assert _reply_labels(sent[0]) == [
        "🇬🇧 Англійська → 🇺🇦 українська",
        "🇺🇦 Українська → 🇬🇧 англійська",
        "⬅️ До режимів слів",
        "🏠 Головне меню",
    ]

    sent.clear()
    bot.process_new_updates([make_message_update("🔗 Пари")])
    assert sent[0]["text"].startswith("🔗 Пари")  # the mode itself (was "в розробці" before v1.1)


def test_words_menu_back_button_restores_the_main_menu(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "word", "слово")
    bot.process_new_updates([make_message_update("/today")])

    sent.clear()
    bot.process_new_updates([make_message_update("🏠 Головне меню")])

    assert _reply_labels(sent[0]) == list(menu._MENUS[menu.MAIN_MENU].labels)


def test_words_menu_button_interrupts_a_pending_text_step(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("✍️ Додати слово")])  # waits for the word to add

    sent.clear()
    bot.process_new_updates([make_message_update("🃏 Картки")])

    assert not ctx.vocab_repo.word_exists(ctx.user.id, "🃏 Картки")
    assert "Обери варіант" in sent[0]["text"]


def test_cards_asks_for_direction_before_starting(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "word", "слово")

    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:cards")])

    assert len(sent) == 1
    # the variants live in the bottom menu, not in inline buttons in the chat
    assert _reply_labels(sent[0])[:2] == ["🇬🇧 Англійська → 🇺🇦 українська", "🇺🇦 Українська → 🇬🇧 англійська"]


def test_fill_blank_forks_into_choice_and_write(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "word", "слово")

    sent.clear()
    bot.process_new_updates([make_message_update("🧩 Речення з пропуском")])

    assert _reply_labels(sent[0]) == [
        "🔘 Вибрати з 3 варіантів",
        "⌨️ Написати самому",
        "⬅️ До режимів слів",
        "🏠 Головне меню",
    ]


def test_variant_button_in_the_bottom_menu_starts_that_variant(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "word", "слово")
    bot.process_new_updates([make_message_update("🃏 Картки")])

    sent.clear()
    bot.process_new_updates([make_message_update("🇬🇧 Англійська → 🇺🇦 українська")])
    assert "*word*" in sent[0]["text"]  # the en_uk card shows the English side

    sent.clear()
    bot.process_new_updates([make_message_update("⌨️ Написати самому")])
    assert "Речення з пропуском" in sent[0]["text"]


def test_variant_menu_back_button_restores_the_words_menu(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "word", "слово")
    bot.process_new_updates([make_message_update("🧩 Речення з пропуском")])

    sent.clear()
    bot.process_new_updates([make_message_update("⬅️ До режимів слів")])

    assert _reply_labels(sent[0]) == list(menu._MENUS[menu.WORDS_MENU].labels)


def test_modes_and_variants_without_a_runner_say_in_development(live_bot, monkeypatch):
    # Every real mode has a runner now ("Пари" got one in v1.1), so a
    # catalogue entry without one is simulated.
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "word", "слово")
    future = study_modes.StudyMode("future", "🧪", "Майбутній", "ще не готовий")
    monkeypatch.setattr(study_modes, "STUDY_MODES", study_modes.STUDY_MODES + (future,))

    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:future")])
    assert len(sent) == 1
    assert "ще в розробці" in sent[0]["text"]


# ----------------------------------------------------------------------
# study mode 1: cards
# ----------------------------------------------------------------------


def test_cards_round_shows_english_front_for_en_uk_direction(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")

    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])

    assert "hello" in sent[0]["text"]
    assert "привіт" not in sent[0]["text"]
    keyboard = sent[0]["kwargs"]["reply_markup"]
    button_texts = [b.text for row in keyboard.keyboard for b in row]
    assert "🔊 Озвучити" in button_texts  # english already on screen before reveal


def test_cards_round_shows_ukrainian_front_for_uk_en_direction_without_audio(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")

    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:cards:uk_en")])

    assert "привіт" in sent[0]["text"]
    assert "hello" not in sent[0]["text"]
    keyboard = sent[0]["kwargs"]["reply_markup"]
    button_texts = [b.text for row in keyboard.keyboard for b in row]
    assert "🔊 Озвучити" not in button_texts  # english not shown yet


def test_cards_reveal_shows_both_sides_and_audio_and_know_again_buttons(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    bot.process_new_updates([make_callback_update("v:mode:cards:uk_en")])

    bot.process_new_updates([make_callback_update("v:cards:show:1")])

    assert len(edits) == 1
    assert "hello" in edits[0]["text"]
    assert "привіт" in edits[0]["text"]
    keyboard = edits[0]["kwargs"]["reply_markup"]
    button_texts = [b.text for row in keyboard.keyboard for b in row]
    assert button_texts == ["🔊 Озвучити", "✅ Вивчив", "🔁 Ще ні"]


def test_cards_know_advances_without_touching_learned_at(live_bot):
    # Cards are shuffled each round (see _start_cards), so word order isn't
    # fixed - read the actually-shown first card off the response instead of
    # assuming insertion order.
    bot, ctx, sent, edits, answered = live_bot
    w1 = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    w2 = ctx.vocab_repo.add_word(ctx.user.id, "bye", "бувай")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])
    first = ctx.vocab_repo.get_word(_card_word_id(sent[-1]))
    other = w2 if first.id == w1.id else w1

    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:know:{first.id}")])

    # "Вивчив" is purely local to this round - it never sets learned_at
    # (SPEC.md 6.1: only "✅ Пакет вивчено" does, for the whole pack at once)
    assert not ctx.vocab_repo.get_word(first.id).is_learned
    assert len(sent) == 1
    assert other.english in sent[0]["text"]  # advanced to the other card

    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:again:{other.id}")])
    assert not ctx.vocab_repo.get_word(other.id).is_learned
    assert "Лишилось повторити: 1 з 2" in sent[0]["text"]


def test_cards_next_round_only_replays_unlearned_words(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w1 = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    w2 = ctx.vocab_repo.add_word(ctx.user.id, "bye", "бувай")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])
    first = ctx.vocab_repo.get_word(_card_word_id(sent[-1]))
    other = w2 if first.id == w1.id else w1
    bot.process_new_updates([make_callback_update(f"v:cards:know:{first.id}")])
    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:again:{other.id}")])
    assert _callbacks(sent[0]) == ["v:cards:round", "v:cards:done"]

    sent.clear()
    bot.process_new_updates([make_callback_update("v:cards:round")])

    assert len(sent) == 1
    assert other.english in sent[0]["text"]
    assert "▓▓▓▓▓▓▓▓▓▓ 1/1" in sent[0]["text"]


def test_cards_round_finishes_automatically_when_nothing_needs_a_retry(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])

    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:know:{w.id}")])

    assert "Пройдено всі слова цього кола карток" in sent[0]["text"]
    assert not ctx.vocab_repo.get_word(w.id).is_learned


def test_cards_done_button_ends_the_round_early(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w1 = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    w2 = ctx.vocab_repo.add_word(ctx.user.id, "bye", "бувай")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])
    bot.process_new_updates([make_callback_update(f"v:cards:again:{w1.id}")])

    sent.clear()
    bot.process_new_updates([make_callback_update("v:cards:done")])
    assert "Гарна робота" in sent[0]["text"]
    assert not ctx.vocab_repo.get_word(w1.id).is_learned  # ending early doesn't force-learn anything


def test_cards_say_button_plays_audio_without_revealing(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr(
        "core.common.tts.synthesize_speech", lambda text, lang="en", slow=False: b"FAKE_MP3"
    )
    w = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])

    bot.sent_voice.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:say:{w.id}")])

    assert len(bot.sent_voice) == 1
    assert bot.sent_voice[0]["kwargs"].get("caption") == "hello"
    assert bot.sent_audio == []  # audio files make a playlist in Telegram, see speech.py


def test_say_gives_one_voice_for_the_tapped_word_and_nothing_on_next_or_finish(live_bot, monkeypatch):
    """Regression: voicing a word, moving on and finishing the round must not
    voice earlier words again - exactly one voice message per tap."""
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr("core.common.tts.synthesize_speech", lambda text, lang="en", slow=False: b"FAKE_MP3")
    first = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    second = ctx.vocab_repo.add_word(ctx.user.id, "bye", "бувай")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])
    order = list(vocab_session.get_runtime(ctx.user.id)["round_word_ids"])
    words = {first.id: "hello", second.id: "bye"}

    bot.process_new_updates([make_callback_update(f"v:cards:say:{order[0]}")])
    bot.process_new_updates([make_callback_update(f"v:cards:say:{order[0]}")])  # double tap
    bot.process_new_updates([make_callback_update(f"v:cards:know:{order[0]}")])  # next word
    assert [v["kwargs"]["caption"] for v in bot.sent_voice] == [words[order[0]]]

    bot.process_new_updates([make_callback_update(f"v:cards:know:{order[1]}")])  # round finished
    bot.process_new_updates([make_callback_update("v:cards:done")])  # mode finished
    assert [v["kwargs"]["caption"] for v in bot.sent_voice] == [words[order[0]]]
    assert bot.sent_audio == []


def test_flashcard_say_then_next_through_the_pack_sends_no_extra_voice(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr("core.common.tts.synthesize_speech", lambda text, lang="en", slow=False: b"FAKE_MP3")
    for i in range(6):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")
    bot.process_new_updates([make_message_update("/today")])
    bot.process_new_updates([make_callback_update("v:mode:full_cycle")])

    for i in range(6):
        bot.process_new_updates([make_callback_update(f"v:fc:show:{i}")])
        if i in (0, 2):
            bot.process_new_updates([make_callback_update(f"v:fc:say:{i}")])
        bot.process_new_updates([make_callback_update(f"v:fc:next:{i}")])  # the last one ends the stage

    assert [v["kwargs"]["caption"] for v in bot.sent_voice] == ["word0", "word2"]
    assert bot.sent_audio == []


def test_cards_with_an_empty_pack_shows_a_friendly_message(live_bot):
    bot, ctx, sent, edits, answered = live_bot

    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])

    assert "немає" in sent[0]["text"].lower()


def _two_card_round(bot, ctx, sent):
    """Starts en_uk cards over two words; returns (first shown, other)."""
    w1 = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    w2 = ctx.vocab_repo.add_word(ctx.user.id, "bye", "бувай")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])
    first = ctx.vocab_repo.get_word(_card_word_id(sent[-1]))
    return first, (w2 if first.id == w1.id else w1)


def test_cards_double_tap_does_not_skip_the_next_card(live_bot):
    # Bug from real use: tapping "Вивчив" twice on one card answered the
    # next card too, so its word flew past unseen.
    bot, ctx, sent, edits, answered = live_bot
    w3 = ctx.vocab_repo.add_word(ctx.user.id, "cat", "кіт")
    first, other = _two_card_round(bot, ctx, sent)
    del w3

    bot.process_new_updates([make_callback_update(f"v:cards:know:{first.id}")])
    second_id = _card_word_id(sent[-1])
    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:know:{first.id}")])  # the stray second tap

    assert sent == []  # nothing advanced
    assert vocab_session.get_runtime(ctx.user.id)["round_word_ids"][1] == second_id
    assert vocab_session.get_runtime(ctx.user.id)["index"] == 1


def test_cards_tap_on_an_older_card_is_ignored(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    first, other = _two_card_round(bot, ctx, sent)
    bot.process_new_updates([make_callback_update(f"v:cards:know:{first.id}")])

    edits.clear()
    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:show:{first.id}")])
    bot.process_new_updates([make_callback_update(f"v:cards:again:{first.id}")])

    assert edits == [] and sent == []
    assert vocab_session.get_runtime(ctx.user.id)["retry_ids"] == []


def test_cards_answered_card_collapses_without_the_other_side(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    first, other = _two_card_round(bot, ctx, sent)
    card_msg_id = vocab_session.get_runtime(ctx.user.id)["current_msg_id"]

    edits.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:know:{first.id}")])

    collapse = [e for e in edits if e["kwargs"]["message_id"] == card_msg_id][-1]
    assert collapse["text"] == f"✅ {first.english}"
    assert first.translation not in collapse["text"]
    assert _callbacks({"kwargs": collapse["kwargs"]}) == [f"v:cards:undo:{first.id}"]


def test_cards_only_the_last_answered_card_keeps_the_undo_button(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "cat", "кіт")
    first, other = _two_card_round(bot, ctx, sent)
    first_msg = vocab_session.get_runtime(ctx.user.id)["current_msg_id"]
    bot.process_new_updates([make_callback_update(f"v:cards:know:{first.id}")])
    second_id = _card_word_id(sent[-1])

    edits.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:again:{second_id}")])

    first_edit = [e for e in edits if e["kwargs"]["message_id"] == first_msg][-1]
    assert first_edit["kwargs"]["reply_markup"] is None

    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:undo:{first.id}")])  # two cards back: refused
    assert "лише останню" in sent[0]["text"]


def test_cards_undo_flips_learned_to_retry(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "cat", "кіт")
    first, other = _two_card_round(bot, ctx, sent)
    bot.process_new_updates([make_callback_update(f"v:cards:know:{first.id}")])

    edits.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:undo:{first.id}")])

    assert vocab_session.get_runtime(ctx.user.id)["retry_ids"] == [first.id]
    assert edits[-1]["text"] == f"🔁 {first.english}"
    assert _callbacks({"kwargs": edits[-1]["kwargs"]}) == [f"v:cards:undo:{first.id}"]

    bot.process_new_updates([make_callback_update(f"v:cards:undo:{first.id}")])  # and back
    assert vocab_session.get_runtime(ctx.user.id)["retry_ids"] == []


def test_cards_undo_on_the_last_card_corrects_the_round_summary(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    first, other = _two_card_round(bot, ctx, sent)
    bot.process_new_updates([make_callback_update(f"v:cards:know:{first.id}")])
    bot.process_new_updates([make_callback_update(f"v:cards:know:{other.id}")])
    assert "Пройдено всі слова" in sent[-1]["text"]

    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:undo:{other.id}")])

    assert "Лишилось повторити: 1 з 2" in sent[-1]["text"]
    sent.clear()
    bot.process_new_updates([make_callback_update("v:cards:round")])
    assert other.english in sent[-1]["text"]


def test_cards_next_round_deletes_the_previous_rounds_cards(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    first, other = _two_card_round(bot, ctx, sent)
    round_msgs = list(vocab_session.get_runtime(ctx.user.id)["card_msg_ids"])
    bot.process_new_updates([make_callback_update(f"v:cards:again:{first.id}")])
    round_msgs = list(vocab_session.get_runtime(ctx.user.id)["card_msg_ids"])
    bot.process_new_updates([make_callback_update(f"v:cards:know:{other.id}")])

    bot.deleted.clear()
    bot.process_new_updates([make_callback_update("v:cards:round")])

    assert bot.deleted == round_msgs and len(round_msgs) == 2


def test_cards_hides_old_cards_by_editing_when_telegram_refuses_to_delete(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    first, other = _two_card_round(bot, ctx, sent)
    bot.process_new_updates([make_callback_update(f"v:cards:again:{first.id}")])
    bot.process_new_updates([make_callback_update(f"v:cards:know:{other.id}")])

    def refuse(*args, **kwargs):
        raise RuntimeError("message can't be deleted")

    bot.delete_message = refuse
    edits.clear()
    bot.process_new_updates([make_callback_update("v:cards:round")])

    assert sum(1 for e in edits if e["text"] == "🃏 картку приховано") == 2


def test_cards_next_round_button_twice_does_not_restart_twice(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    first, other = _two_card_round(bot, ctx, sent)
    bot.process_new_updates([make_callback_update(f"v:cards:again:{first.id}")])
    bot.process_new_updates([make_callback_update(f"v:cards:know:{other.id}")])
    bot.process_new_updates([make_callback_update("v:cards:round")])

    sent.clear()
    bot.process_new_updates([make_callback_update("v:cards:round")])

    assert "неактуальне" in sent[0]["text"]


def test_cards_round_order_is_shuffled(live_bot, monkeypatch):
    # random.shuffle is patched to a no-op reverse, so the round order is
    # provably not just "insertion order" - it reflects whatever
    # interfaces.telegram.handlers.vocab.random.shuffle does.
    bot, ctx, sent, edits, answered = live_bot
    words = [ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"tr{i}") for i in range(5)]
    monkeypatch.setattr(
        "interfaces.telegram.handlers.vocab.random.shuffle", lambda seq: seq.reverse()
    )

    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])

    assert _card_word_id(sent[-1]) == words[-1].id


# ----------------------------------------------------------------------
# study mode 3: translate uk -> en
# ----------------------------------------------------------------------


def test_translate_shows_a_tip_then_the_first_question(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")

    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:translate")])

    assert len(sent) == 2
    assert "автокорек" in sent[0]["text"].lower()
    assert "привіт" in sent[1]["text"]


def test_translate_correct_answer_advances_and_is_never_asked_again(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w1 = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    w2 = ctx.vocab_repo.add_word(ctx.user.id, "bye", "бувай")
    bot.process_new_updates([make_callback_update("v:mode:translate")])
    first = _current_translate_word(ctx, sent)
    other = w2 if first.id == w1.id else w1

    sent.clear()
    bot.process_new_updates([make_message_update(first.english)])

    assert any("Правильно" in m["text"] for m in sent)
    assert any(other.translation in m["text"] for m in sent)  # moved on to the other word


def test_translate_wrong_answer_is_requeued_with_an_autocorrect_button(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    bot.process_new_updates([make_callback_update("v:mode:translate")])

    sent.clear()
    bot.process_new_updates([make_message_update("nonsense")])

    assert "❌" in sent[0]["text"]
    assert "hello" in sent[0]["text"]
    assert _callbacks(sent[0]) == [f"v:tr:ok:{w.id}"]
    assert "привіт" in sent[1]["text"]  # only word in the pack -> requeued and asked again


def test_a_command_during_translate_runs_as_a_command_not_as_an_answer(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    bot.process_new_updates([make_callback_update("v:mode:translate")])

    sent.clear()
    bot.process_new_updates([make_message_update("/help")])

    assert not any("❌" in m["text"] for m in sent)
    assert any("Що вміє бот" in m["text"] for m in sent)
    sent.clear()
    bot.process_new_updates([make_message_update("hello")])  # no longer waited for
    assert not any("Правильно" in m["text"] or "❌" in m["text"] for m in sent)


def test_translate_accepts_any_word_sharing_the_shown_translation(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w1 = ctx.vocab_repo.add_word(ctx.user.id, "answer", "відповідь")
    w2 = ctx.vocab_repo.add_word(ctx.user.id, "response", "відповідь")
    bot.process_new_updates([make_callback_update("v:mode:translate")])
    first = _current_translate_word(ctx, sent)
    synonym = w2 if first.id == w1.id else w1

    sent.clear()
    bot.process_new_updates([make_message_update(synonym.english)])

    assert any("Правильно" in m["text"] for m in sent)


def test_translate_session_finishes_with_no_mistakes(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    bot.process_new_updates([make_callback_update("v:mode:translate")])

    sent.clear()
    bot.process_new_updates([make_message_update("hello")])

    assert any("Переклад завершено" in m["text"] for m in sent)
    assert any("Без жодної помилки" in m["text"] for m in sent)


def test_translate_autocorrect_button_fixes_score_without_resending_a_question(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w1 = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    w2 = ctx.vocab_repo.add_word(ctx.user.id, "bye", "бувай")
    bot.process_new_updates([make_callback_update("v:mode:translate")])
    first = _current_translate_word(ctx, sent)
    other = w2 if first.id == w1.id else w1

    sent.clear()
    bot.process_new_updates([make_message_update("nonsense")])  # wrong answer for `first`
    assert other.translation in sent[-1]["text"]  # already moved on to `other`

    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:tr:ok:{first.id}")])
    assert len(sent) == 1  # bookkeeping only - no second question sent
    assert "Зараховано" in sent[0]["text"]

    sent.clear()
    bot.process_new_updates([make_message_update(other.english)])
    assert any("Переклад завершено" in m["text"] for m in sent)
    assert any("Без жодної помилки" in m["text"] for m in sent)  # the retracted mistake didn't count


def test_translate_autocorrect_button_on_an_already_resolved_word_is_a_no_op(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    bot.process_new_updates([make_callback_update("v:mode:translate")])
    bot.process_new_updates([make_message_update("nonsense")])  # wrong, requeued, asked again
    bot.process_new_updates([make_message_update("hello")])  # correct this time -> session finished

    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:tr:ok:{w.id}")])
    assert "вже опрацьоване" in sent[0]["text"].lower()


def test_translate_with_an_empty_pack_shows_a_friendly_message(live_bot):
    bot, ctx, sent, edits, answered = live_bot

    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:translate")])

    assert "немає" in sent[0]["text"].lower()


def test_translate_menu_button_interrupts_a_pending_answer(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    bot.process_new_updates([make_callback_update("v:mode:translate")])

    sent.clear()
    bot.process_new_updates([make_message_update("🔔 Нагадування")])
    assert any("Нотифікації" in m["text"] for m in sent)


def test_unknown_mode_or_variant_is_rejected(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "word", "слово")

    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:nope")])
    assert "Невідомий режим" in sent[0]["text"]

    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:cards:nope")])
    assert "Невідомий варіант" in sent[0]["text"]


def test_back_button_returns_to_the_hub(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "word", "слово")

    sent.clear()
    bot.process_new_updates([make_callback_update("v:hub")])

    assert "Слова на день" in sent[0]["text"]
    assert "🃏 Картки" in _reply_labels(sent[-1])


# ----------------------------------------------------------------------
# word pack lifecycle + progress shared between study modes (SPEC.md 6.1)
# ----------------------------------------------------------------------


def test_pack_is_the_same_across_repeated_today_visits(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for i in range(6):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")

    bot.process_new_updates([make_message_update("/today")])
    pack1 = ctx.vocab_repo.get_active_pack(ctx.user.id)

    sent.clear()
    bot.process_new_updates([make_message_update("/today")])
    pack2 = ctx.vocab_repo.get_active_pack(ctx.user.id)

    assert pack1.id == pack2.id
    assert "6 нових + 0 вивчених" in sent[0]["text"]


def test_pack_persists_even_after_visiting_the_main_menu(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "word", "слово")
    bot.process_new_updates([make_message_update("/today")])
    pack1 = ctx.vocab_repo.get_active_pack(ctx.user.id)

    bot.process_new_updates([make_message_update("🏠 Головне меню")])
    bot.process_new_updates([make_message_update("/today")])

    assert ctx.vocab_repo.get_active_pack(ctx.user.id).id == pack1.id


def test_word_correctly_answered_in_one_mode_still_appears_in_another(live_bot):
    # SPEC.md 6.1: each mode's progress is local and isolated from the
    # global state - answering a word right in translate must NOT make it
    # disappear from cards. Cards always deals the full pack.
    bot, ctx, sent, edits, answered = live_bot
    w1 = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    w2 = ctx.vocab_repo.add_word(ctx.user.id, "bye", "бувай")

    bot.process_new_updates([make_callback_update("v:mode:translate")])
    first = _current_translate_word(ctx, sent)
    other = w2 if first.id == w1.id else w1
    bot.process_new_updates([make_message_update(first.english)])
    assert not ctx.vocab_repo.get_word(first.id).is_learned  # translate never touches learned_at

    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])
    assert "1/2" in sent[0]["text"]  # both pack words are in play, `first` might be shown first or second


def test_cards_does_not_shrink_pack_for_translate(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])
    bot.process_new_updates([make_callback_update(f"v:cards:know:{w.id}")])
    assert not ctx.vocab_repo.get_word(w.id).is_learned  # cards never touches learned_at either

    # translate, in the same pack, still offers the same word
    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:translate")])
    assert "привіт" in sent[1]["text"]


def test_restarting_a_mode_deals_the_full_pack_again(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w1 = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    w2 = ctx.vocab_repo.add_word(ctx.user.id, "bye", "бувай")

    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])
    first = ctx.vocab_repo.get_word(_card_word_id(sent[-1]))
    other = w2 if first.id == w1.id else w1
    bot.process_new_updates([make_callback_update(f"v:cards:know:{first.id}")])
    bot.process_new_updates([make_callback_update(f"v:cards:know:{other.id}")])
    assert "Пройдено всі слова цього кола карток" in sent[-1]["text"]

    # starting cards again (from the words menu) gives out both words again
    sent.clear()
    bot.process_new_updates([make_message_update("🃏 Картки")])
    bot.process_new_updates([make_message_update("🇬🇧 Англійська → 🇺🇦 українська")])
    assert "1/2" in sent[-1]["text"]


def test_pack_learned_button_is_in_the_words_menu(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "word", "слово")

    bot.process_new_updates([make_message_update("/today")])

    assert menu.PACK_LEARNED_LABEL in _reply_labels(sent[-1])


def test_pack_learned_button_transfers_the_whole_pack_at_once(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    words = [ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"tr{i}") for i in range(3)]
    old_pack = vocab_session.get_or_create_active_pack(ctx.vocab_repo, ctx.user.id)

    sent.clear()
    bot.process_new_updates([make_message_update(menu.PACK_LEARNED_LABEL)])
    assert "Ви впевнені" in sent[0]["text"] and "3 слів" in sent[0]["text"]
    assert not any(ctx.vocab_repo.get_word(w.id).is_learned for w in words)  # nothing happens before "Так"

    sent.clear()
    bot.process_new_updates([make_callback_update("v:pack:yes")])
    assert all(ctx.vocab_repo.get_word(w.id).is_learned for w in words)
    assert ctx.vocab_repo.get_pack(old_pack.id).status == "completed"
    new_pack = ctx.vocab_repo.get_active_pack(ctx.user.id)
    assert new_pack.id != old_pack.id
    assert "🎉" in sent[0]["text"]
    assert "Слова на день" in sent[1]["text"]


def test_pack_learned_no_keeps_the_pack(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    words = [ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"tr{i}") for i in range(3)]
    pack = vocab_session.get_or_create_active_pack(ctx.vocab_repo, ctx.user.id)

    bot.process_new_updates([make_message_update(menu.PACK_LEARNED_LABEL)])
    bot.process_new_updates([make_callback_update("v:pack:no")])
    assert "лишається" in edits[-1]["text"]
    assert ctx.vocab_repo.get_active_pack(ctx.user.id).id == pack.id
    assert not any(ctx.vocab_repo.get_word(w.id).is_learned for w in words)


def test_pack_learned_button_does_not_mark_words_via_a_study_mode(live_bot):
    # The bug this whole section guards against: a study mode's own "correct
    # answer" / "know" signal must never promote a word to learned_at by
    # itself - only "✅ Пакет вивчено" does, and only for the whole pack.
    bot, ctx, sent, edits, answered = live_bot
    w = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])
    bot.process_new_updates([make_callback_update(f"v:cards:know:{w.id}")])
    bot.process_new_updates([make_callback_update("v:mode:translate")])
    bot.process_new_updates([make_message_update("hello")])

    assert not ctx.vocab_repo.get_word(w.id).is_learned


def test_pack_learned_with_an_empty_pack_is_a_friendly_no_op(live_bot):
    bot, ctx, sent, edits, answered = live_bot

    sent.clear()
    bot.process_new_updates([make_message_update(menu.PACK_LEARNED_LABEL)])

    assert "немає" in sent[0]["text"].lower()


# ----------------------------------------------------------------------
# /notify: configurable quiet hours
# ----------------------------------------------------------------------


def test_flashcard_pronunciation_button(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr(
        "core.common.tts.synthesize_speech", lambda text, lang="en", slow=False: b"FAKE_MP3"
    )
    for i in range(6):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")

    bot.process_new_updates([make_message_update("/today")])
    bot.process_new_updates([make_callback_update("v:mode:full_cycle")])
    bot.process_new_updates([make_callback_update("v:fc:show:0")])

    bot.sent_voice.clear()
    bot.process_new_updates([make_callback_update("v:fc:say:0")])
    assert len(bot.sent_voice) == 1
    assert bot.sent_voice[0]["kwargs"].get("caption") == "word0"


def test_flashcard_pronunciation_button_handles_tts_failure(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr(
        "core.common.tts.synthesize_speech", lambda text, lang="en", slow=False: None
    )
    for i in range(6):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")

    bot.process_new_updates([make_message_update("/today")])
    bot.process_new_updates([make_callback_update("v:mode:full_cycle")])
    bot.process_new_updates([make_callback_update("v:fc:show:0")])

    sent.clear()
    bot.process_new_updates([make_callback_update("v:fc:say:0")])
    assert len(bot.sent_voice) == 0
    assert any("не вдалося" in m["text"].lower() for m in sent)


def test_add_word_pronunciation_button(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr(
        "core.common.tts.synthesize_speech", lambda text, lang="en", slow=False: b"FAKE_MP3"
    )

    bot.process_new_updates([make_message_update("/add")])
    bot.process_new_updates([make_message_update("hello")])
    word = ctx.vocab_repo.get_word(1)
    assert word.english == "hello"

    bot.process_new_updates([make_callback_update(f"v:say:{word.id}")])
    assert len(bot.sent_voice) == 1


def test_notify_quiet_hours_picked_from_grid(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("/notify")])

    settings = ctx.notif_repo.get_settings(ctx.user.id)
    assert settings.quiet_hours_start == 22  # default

    edits.clear()
    bot.process_new_updates([make_callback_update("n:qs")])
    buttons = [b for row in edits[0]["kwargs"]["reply_markup"].keyboard for b in row]
    assert len([b for b in buttons if b.callback_data.startswith("n:qs:")]) == 24

    bot.process_new_updates([make_callback_update("n:qs:1")])
    bot.process_new_updates([make_callback_update("n:qe:7")])
    settings = ctx.notif_repo.get_settings(ctx.user.id)
    assert (settings.quiet_hours_start, settings.quiet_hours_end) == (1, 7)


def test_notify_equal_quiet_hours_shown_as_disabled(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_callback_update("n:qs:9")])
    edits.clear()
    bot.process_new_updates([make_callback_update("n:qe:9")])
    assert "Не турбувати: вимкнено" in edits[0]["text"]


# ----------------------------------------------------------------------
# study mode 4: fill the blank
# ----------------------------------------------------------------------


def _fb_word(ctx, english="go", translation="йти", answer="went"):
    word = ctx.vocab_repo.add_word(ctx.user.id, english, translation)
    ctx.vocab_repo.add_prepared_sentences(
        word.id,
        [(f"Yesterday we ___ home ({i}).", answer, f"Учора ми пішли додому ({i}).") for i in (1, 2, 3)],
    )
    return word


def _fb_questions(sent) -> list[dict]:
    return [m for m in sent if any(p in (m["text"] or "") for p in ("Напиши пропущене слово", "Обери пропущене слово"))]


def test_fill_blank_write_correct_answer_finishes_the_run_without_touching_learned_at(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    word = _fb_word(ctx)

    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:fill_blank:write")])
    question = _fb_questions(sent)[0]
    assert "Yesterday we ___ home (1)." in question["text"]
    assert question["kwargs"].get("parse_mode") is None  # "___" would break Markdown

    sent.clear()
    bot.process_new_updates([make_message_update("went")])
    assert sent[0]["text"].startswith("✅")
    assert "WENT" in sent[0]["text"]
    # SPEC.md 6.1: a mode's own progress is local - only "✅ Пакет вивчено" sets learned_at
    assert not ctx.vocab_repo.get_word(word.id).is_learned
    assert "завершено" in sent[-1]["text"]


def test_fill_blank_accepts_the_base_form_too(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    _fb_word(ctx)
    bot.process_new_updates([make_callback_update("v:mode:fill_blank:write")])

    sent.clear()
    bot.process_new_updates([make_message_update("Go")])
    assert sent[0]["text"].startswith("✅")


def test_fill_blank_wrong_answer_retries_later_with_the_next_sentence(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    words = [_fb_word(ctx, f"w{i}", f"с{i}", f"w{i}") for i in range(5)]
    bot.process_new_updates([make_callback_update("v:mode:fill_blank:write")])
    first = vocab_session.get_runtime(ctx.user.id)["queue"][0]

    sent.clear()
    bot.process_new_updates([make_message_update("nonsense")])
    assert sent[0]["text"].startswith("❌")
    assert _callbacks(sent[0]) == [f"v:fb:ok:{first}"]
    queue = vocab_session.get_runtime(ctx.user.id)["queue"]
    assert queue.index(first) == 3  # comes back after 3 other words, not right away
    assert vocab_session.get_runtime(ctx.user.id)["attempts"][first] == 1

    first_word = next(w for w in words if w.id == first)
    for _ in range(3):
        current = vocab_session.get_runtime(ctx.user.id)["queue"][0]
        bot.process_new_updates([make_message_update(next(w.english for w in words if w.id == current))])
    retry = _fb_questions(sent)[-1]
    assert "(2)" in retry["text"]  # the second prepared sentence, not the first again
    assert vocab_session.get_runtime(ctx.user.id)["current"]["word_id"] == first_word.id


def test_fill_blank_falls_back_to_ai_after_the_three_prepared_sentences(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    word = _fb_word(ctx)
    bot.process_new_updates([make_callback_update("v:mode:fill_blank:write")])

    for _ in range(3):
        bot.process_new_updates([make_message_update("nonsense")])

    last = _fb_questions(sent)[-1]
    assert "[test mode]" in last["text"]  # FakeProvider's generated sentence
    stored = ctx.vocab_repo.get_sentences(word.id)
    assert [s.source for s in stored] == ["prepared", "prepared", "prepared", "fake"]


def test_fill_blank_word_without_prepared_sentences_uses_ai_right_away(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "brave", "хоробрий")

    sent.clear()
    bot.process_new_updates([make_callback_update("v:mode:fill_blank:write")])
    assert "[test mode]" in _fb_questions(sent)[0]["text"]


def test_fill_blank_translation_button_adds_the_ukrainian_sentence(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    _fb_word(ctx)
    bot.process_new_updates([make_callback_update("v:mode:fill_blank:write")])
    question = _fb_questions(sent)[0]
    tr_data = _callbacks(question)[0]
    assert tr_data.startswith("v:fb:tr:")

    bot.process_new_updates([make_callback_update(tr_data)])
    assert "Учора ми пішли додому (1)." in edits[-1]["text"]
    # the translation button is gone, the rest stay while the question is live
    assert _callbacks({"kwargs": edits[-1]["kwargs"]}) == [question_cb for question_cb in _callbacks(question)[1:]]


def test_fill_blank_choice_offers_three_options_and_grades_the_tap(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    words = [_fb_word(ctx, f"w{i}", f"с{i}", f"w{i}") for i in range(3)]
    bot.process_new_updates([make_callback_update("v:mode:fill_blank:choice")])
    state = vocab_session.get_runtime(ctx.user.id)
    word_id = state["current"]["word_id"]
    options = state["current"]["options"]
    assert len(options) == 3 and len(set(options)) == 3
    right = options.index(next(w.english for w in words if w.id == word_id))

    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:fb:pick:{word_id}:{right}")])
    assert sent[0]["text"].startswith("✅")


def test_fill_blank_skip_requeues_and_done_shows_a_summary(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    word = _fb_word(ctx)
    bot.process_new_updates([make_callback_update("v:mode:fill_blank:choice")])
    assert "v:fb:done" not in _inline_data(sent[-1]["kwargs"]["reply_markup"])  # no finish button on every sentence

    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:fb:skip:{word.id}")])
    assert sent[0]["text"].startswith("🤷")
    assert vocab_session.get_runtime(ctx.user.id)["queue"] == [word.id]

    sent.clear()
    bot.process_new_updates([make_callback_update("v:fb:done")])  # still handled for older messages
    assert "зупинено" in sent[-1]["text"]
    assert "go" in sent[-1]["text"]  # listed among the words that needed a repeat
    assert vocab_session.get_runtime(ctx.user.id) == {}


def test_fill_blank_autocorrect_button_counts_the_word_without_touching_learned_at(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    word = _fb_word(ctx)
    bot.process_new_updates([make_callback_update("v:mode:fill_blank:write")])
    bot.process_new_updates([make_message_update("wnet")])

    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:fb:ok:{word.id}")])
    assert "Зараховано" in sent[0]["text"]
    assert not ctx.vocab_repo.get_word(word.id).is_learned
    assert "завершено" in sent[-1]["text"]


def test_fill_blank_always_deals_the_full_pack_regardless_of_other_modes(live_bot):
    # SPEC.md 6.1: no mode's local progress is shared with another - fill
    # the blank must still offer a word another mode already answered right.
    bot, ctx, sent, edits, answered = live_bot
    w1 = _fb_word(ctx, "go", "йти", "went")
    w2 = _fb_word(ctx, "run", "бігти", "ran")
    bot.process_new_updates([make_callback_update("v:mode:translate")])
    first = _current_translate_word(ctx, sent)
    bot.process_new_updates([make_message_update(first.english)])  # answered correctly elsewhere

    bot.process_new_updates([make_callback_update("v:mode:fill_blank:write")])
    assert set(vocab_session.get_runtime(ctx.user.id)["queue"]) == {w1.id, w2.id}


def test_fill_blank_choice_options_share_the_answers_capitalisation(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    word = ctx.vocab_repo.add_word(ctx.user.id, "both", "обидва")
    ctx.vocab_repo.add_prepared_sentences(
        word.id, [("___ my parents are teachers.", "Both", "Обоє моїх батьків — вчителі.")] * 3
    )
    ctx.vocab_repo.add_word(ctx.user.id, "soil", "ґрунт")
    ctx.vocab_repo.add_word(ctx.user.id, "throw", "кинути")

    bot.process_new_updates([make_callback_update("v:mode:fill_blank:choice")])
    state = vocab_session.get_runtime(ctx.user.id)
    while state["current"]["word_id"] != word.id:  # answer the other words first
        bot.process_new_updates([make_callback_update(f"v:fb:skip:{state['current']['word_id']}")])

    assert all(o[0].isupper() for o in state["current"]["options"])


# ---------------------------------------------------------------------------
# "✍️ Додати слово" mode
# ---------------------------------------------------------------------------


def test_add_mode_shows_its_own_menu_and_waits_for_a_word(live_bot):
    bot, ctx, sent, edits, answered = live_bot

    bot.process_new_updates([make_message_update("✍️ Додати слово")])

    assert _reply_labels(sent[0]) == list(menu._MENUS[menu.ADD_WORD_MENU].labels)
    assert vocab_session.get_runtime(ctx.user.id)["mode"] == "add_word"


def test_add_mode_adds_a_correct_word_with_translation_and_3_sentences(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("✍️ Додати слово")])

    sent.clear()
    bot.process_new_updates([make_message_update("  Hello  ")])

    word = ctx.vocab_repo.find_word(ctx.user.id, "hello")
    assert word is not None and word.translation == "переклад: hello"
    assert len(ctx.vocab_repo.get_sentences(word.id)) == 3
    assert "Додано" in sent[0]["text"] and "переклад: hello" in sent[0]["text"]
    assert "Наступне слово" in sent[-1]["text"]  # the mode keeps going

    sent.clear()
    bot.process_new_updates([make_message_update("world")])
    assert ctx.vocab_repo.word_exists(ctx.user.id, "world")


def test_add_mode_reports_a_duplicate_without_asking_the_ai(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "apple", "яблуко")

    def fail(text):
        raise AssertionError("AI must not be asked about a word already in the base")

    monkeypatch.setattr(ctx.provider, "check_word", fail)
    bot.process_new_updates([make_message_update("✍️ Додати слово")])
    sent.clear()
    bot.process_new_updates([make_message_update("Apple")])

    assert "вже є в базі" in sent[0]["text"] and "яблуко" in sent[0]["text"]
    assert ctx.vocab_repo.count_words(ctx.user.id) == 1


def test_add_mode_reports_a_duplicate_of_the_corrected_spelling(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "give up", "здаватися")
    monkeypatch.setattr(
        ctx.provider, "check_word", lambda text: WordCheck(status=WORD_OK, word="give up", translation="здаватися")
    )
    bot.process_new_updates([make_message_update("✍️ Додати слово")])
    sent.clear()
    bot.process_new_updates([make_message_update("give  up!")])

    assert "вже є в базі" in sent[0]["text"]
    assert ctx.vocab_repo.count_words(ctx.user.id) == 1


def test_add_mode_says_gibberish_does_not_exist(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("✍️ Додати слово")])

    sent.clear()
    bot.process_new_updates([make_message_update("xzqwrt")])

    assert "не існує" in sent[0]["text"]
    assert ctx.vocab_repo.count_words(ctx.user.id) == 0


def test_add_mode_suggests_corrections_for_a_typo_and_adds_the_picked_one(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr(
        ctx.provider,
        "check_word",
        lambda text: WordCheck(
            status=WORD_TYPO,
            suggestions=[WordSuggestion("receive", "отримувати"), WordSuggestion("recipe", "рецепт")],
        ),
    )
    bot.process_new_updates([make_message_update("✍️ Додати слово")])
    sent.clear()
    bot.process_new_updates([make_message_update("recieve")])

    assert "мали на увазі" in sent[0]["text"] and "receive — отримувати" in sent[0]["text"]
    assert ctx.vocab_repo.count_words(ctx.user.id) == 0

    bot.process_new_updates([make_callback_update("v:add:pick:0")])
    word = ctx.vocab_repo.find_word(ctx.user.id, "receive")
    assert word.translation == "отримувати"
    assert len(ctx.vocab_repo.get_sentences(word.id)) == 3

    sent.clear()
    bot.process_new_updates([make_callback_update("v:add:pick:1")])  # the list is used up
    assert "неактуальні" in sent[0]["text"]
    assert not ctx.vocab_repo.word_exists(ctx.user.id, "recipe")


def test_add_mode_still_adds_the_word_when_sentences_fail(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot

    def fail(*args):
        raise AIGenerationError("boom")

    monkeypatch.setattr(ctx.provider, "generate_word_material", fail)  # sentences + note, one request
    bot.process_new_updates([make_message_update("✍️ Додати слово")])
    bot.process_new_updates([make_message_update("hello")])

    word = ctx.vocab_repo.find_word(ctx.user.id, "hello")
    assert word is not None and ctx.vocab_repo.get_sentences(word.id) == []


def test_add_mode_menu_button_leaves_the_mode(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("✍️ Додати слово")])

    sent.clear()
    bot.process_new_updates([make_message_update("🏠 Головне меню")])

    assert _reply_labels(sent[0]) == list(menu._MENUS[menu.MAIN_MENU].labels)
    assert ctx.vocab_repo.count_words(ctx.user.id) == 0
    bot.process_new_updates([make_message_update("hello")])  # no longer in the mode
    assert ctx.vocab_repo.count_words(ctx.user.id) == 0


# ----------------------------------------------------------------------
# strict spelling (v1.1): a near miss is a mistake with a hint
# ----------------------------------------------------------------------


def test_translate_near_miss_is_counted_as_a_mistake_with_a_hint(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    word = ctx.vocab_repo.add_word(ctx.user.id, "patience", "терпіння")
    bot.process_new_updates([make_callback_update("v:mode:translate")])

    sent.clear()
    bot.process_new_updates([make_message_update("patince")])

    feedback = sent[0]["text"]
    assert feedback.startswith("🟡 Майже!")
    assert "пропущено «e»" in feedback
    state = vocab_session.get_runtime(ctx.user.id)
    assert state["mistakes"] == 1 and state["queue"] == [word.id]
    assert _callbacks(sent[0]) == [f"v:tr:ok:{word.id}"]  # the manual override stays


def test_fill_blank_near_miss_is_a_mistake(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    word = ctx.vocab_repo.add_word(ctx.user.id, "patience", "терпіння")
    ctx.vocab_repo.add_sentence(word.id, "You need ___ to learn.", "patience", "Потрібне терпіння.", "prepared")
    bot.process_new_updates([make_callback_update("v:mode:fill_blank:write")])

    sent.clear()
    bot.process_new_updates([make_message_update("patiense")])

    assert sent[0]["text"].startswith("🟡 Майже!")
    assert vocab_session.get_runtime(ctx.user.id)["mistakes"] == 1


def test_fill_blank_rerun_starts_with_a_different_sentence(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    _fb_word(ctx)

    firsts = []
    for _ in range(3):
        sent.clear()
        bot.process_new_updates([make_callback_update("v:mode:fill_blank:write")])
        firsts.append(_fb_questions(sent)[0]["text"])
        bot.process_new_updates([make_message_update("went")])

    assert "(1)" in firsts[0] and "(2)" in firsts[1] and "(3)" in firsts[2]


# ----------------------------------------------------------------------
# study mode 2: match pairs
# ----------------------------------------------------------------------


def _match_buttons(markup) -> list[tuple[str, str, str, str]]:
    return [(r[0].text, r[0].callback_data, r[1].text, r[1].callback_data) for r in markup.keyboard]


def _solve_match_round(bot, ctx):
    """Taps every right pair of the current round; returns the edits' texts."""
    state = vocab_session.get_runtime(ctx.user.id)
    for row in range(len(state["words"])):
        if row in state["done_left"]:
            continue
        slot = state["right"].index(row)
        bot.process_new_updates([make_callback_update(f"v:mt:l:{row}")])
        bot.process_new_updates([make_callback_update(f"v:mt:r:{slot}")])


def test_match_shows_english_left_and_translations_right(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for i in range(5):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")

    sent.clear()
    bot.process_new_updates([make_message_update("🔗 Пари")])

    grid = _match_buttons(sent[-1]["kwargs"]["reply_markup"])
    assert len(grid) == 5
    assert {g[0] for g in grid} == {f"word{i}" for i in range(5)}
    assert {g[2] for g in grid} == {f"переклад{i}" for i in range(5)}
    assert all(g[1].startswith("v:mt:l:") and g[3].startswith("v:mt:r:") for g in grid)


def test_match_right_pair_is_marked_and_wrong_pair_counts_a_mistake(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for i in range(5):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")
    bot.process_new_updates([make_callback_update("v:mode:match")])
    state = vocab_session.get_runtime(ctx.user.id)
    right_slot = state["right"].index(0)
    wrong_slot = state["right"].index(1)

    bot.process_new_updates([make_callback_update("v:mt:l:0")])
    bot.process_new_updates([make_callback_update(f"v:mt:r:{wrong_slot}")])
    assert "❌" in edits[-1]["text"] and state["mistakes"] == 1

    bot.process_new_updates([make_callback_update(f"v:mt:r:{right_slot}")])  # right side first works too
    bot.process_new_updates([make_callback_update("v:mt:l:0")])
    assert "✅" in edits[-1]["text"]
    grid = _match_buttons(edits[-1]["kwargs"]["reply_markup"])
    assert grid[0][0].startswith("✅") and grid[0][1] == "v:mt:x"
    assert not ctx.vocab_repo.get_word(state["words"][0]).is_learned


def test_match_plays_the_whole_pack_in_rounds_then_summarises(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for i in range(7):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")
    bot.process_new_updates([make_callback_update("v:mode:match")])

    _solve_match_round(bot, ctx)
    assert _callbacks(sent[-1]) == ["v:mt:next", "v:mt:done"]

    bot.process_new_updates([make_callback_update("v:mt:next")])
    state = vocab_session.get_runtime(ctx.user.id)
    assert state["own_count"] == 2 and len(state["words"]) == 5  # short round topped up
    _solve_match_round(bot, ctx)

    assert "Пари завершено" in sent[-1]["text"]
    assert "Слів пакета пройдено: 7" in sent[-1]["text"]


def test_match_synonyms_with_the_same_translation_match_either_way(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "answer", "відповідь")
    ctx.vocab_repo.add_word(ctx.user.id, "response", "відповідь")
    bot.process_new_updates([make_callback_update("v:mode:match")])
    state = vocab_session.get_runtime(ctx.user.id)
    words = [ctx.vocab_repo.get_word(i) for i in state["words"]]
    a = next(i for i, w in enumerate(words) if w.english == "answer")
    r = next(i for i, w in enumerate(words) if w.english == "response")

    bot.process_new_updates([make_callback_update(f"v:mt:l:{a}")])
    bot.process_new_updates([make_callback_update(f"v:mt:r:{state['right'].index(r)}")])

    assert state["mistakes"] == 0 and a in state["done_left"] and r in state["done_right"]


def test_match_done_button_ends_early_with_a_summary(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for i in range(7):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")
    bot.process_new_updates([make_callback_update("v:mode:match")])
    _solve_match_round(bot, ctx)

    bot.process_new_updates([make_callback_update("v:mt:done")])

    assert "Пари завершено" in sent[-1]["text"] and "пройдено: 5" in sent[-1]["text"]
    assert vocab_session.get_runtime(ctx.user.id) == {}


# ----------------------------------------------------------------------
# motivation (v1.1): active days, medals, /stats, /notify
# ----------------------------------------------------------------------


def test_answering_a_card_marks_the_day_active(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])

    bot.process_new_updates([make_callback_update(f"v:cards:know:{w.id}")])

    assert ctx.motivation_repo.active_days(ctx.user.id) == {clock.today()}


def test_reaching_a_streak_milestone_sends_a_medal_once(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    today = clock.today()
    for back in (1, 2):
        ctx.motivation_repo.record_activity(ctx.user.id, today - timedelta(days=back))
    w = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])

    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:know:{w.id}")])

    medal_msgs = [m for m in sent if "Нова медаль" in m["text"]]
    assert len(medal_msgs) == 1 and "Перші кроки" in medal_msgs[0]["text"]

    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])
    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:cards:know:{w.id}")])
    assert not any("Нова медаль" in m["text"] for m in sent)


def test_stats_shows_streak_and_medals(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    today = clock.today()
    for back in range(3):
        ctx.motivation_repo.record_activity(ctx.user.id, today - timedelta(days=back))
    ctx.motivation_repo.award(ctx.user.id, "streak_3")

    sent.clear()
    bot.process_new_updates([make_message_update("/stats")])

    text = sent[0]["text"]
    assert "Серія:* 3 дн." in text
    assert "Перші кроки" in text
    assert "До медалі 🔥 «Тиждень»: ще 4 дн." in text


def test_notify_can_toggle_and_move_the_streak_reminder(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("/notify")])
    assert "v:" not in str(_callbacks(sent[-1]))
    assert "n:st" in _callbacks(sent[-1]) and "n:sh" in _callbacks(sent[-1])

    bot.process_new_updates([make_callback_update("n:st")])
    assert not ctx.notif_repo.get_settings(ctx.user.id).streak_reminder_enabled

    bot.process_new_updates([make_callback_update("n:sh:21")])
    assert ctx.notif_repo.get_settings(ctx.user.id).streak_reminder_hour == 21


# ----------------------------------------------------------------------
# writing (v1.1)
# ----------------------------------------------------------------------

LONG_TEXT = (
    "Last summer I went to the mountains with my friends. We walked a lot, cooked dinner on a fire "
    "and talked about our plans. The weather was great and the views were amazing every single day. "
    "I want to go there again next year because it was really fun and relaxing for everyone."
)


def test_main_menu_has_writing_and_it_opens_its_own_menu(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("/menu")])
    assert "📝 Письмо" in _reply_labels(sent[-1])

    sent.clear()
    bot.process_new_updates([make_message_update("📝 Письмо")])

    assert _reply_labels(sent[-1]) == list(menu._MENUS[menu.WRITING_MENU].labels)


def test_topic_task_review_flow(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for i in range(6):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"слово{i}")

    sent.clear()
    bot.process_new_updates([make_message_update(menu.WRITING_TOPIC_LABEL)])
    task_msg = next(m for m in sent if "Тема:" in m["text"])
    assert task_msg["text"].count("• word") == 5
    assert "80–150" in task_msg["text"]

    sent.clear()
    bot.process_new_updates([make_message_update(LONG_TEXT)])

    texts = [m["text"] for m in sent]
    assert any(t.startswith("📝 Оцінка: 15/20 · рівень ≈ B1") for t in texts)
    assert any("❌ word" in t and "не вжито" in t for t in texts)
    assert any(t.startswith("🔍 Помилки (1)") for t in texts)
    assert any(t.startswith("✍️ Виправлений текст") for t in texts)
    assert ctx.motivation_repo.active_days(ctx.user.id)  # writing counts as activity
    count, average, best = ctx.writing_repo.stats(ctx.user.id)
    assert (count, best) == (1, 15)


def test_too_short_text_is_not_sent_to_the_ai(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    calls = []
    real = ctx.provider.review_writing

    def recording(*args):
        calls.append(args)
        return real(*args)

    monkeypatch.setattr(ctx.provider, "review_writing", recording)
    bot.process_new_updates([make_message_update(menu.WRITING_TOPIC_LABEL)])

    sent.clear()
    bot.process_new_updates([make_message_update("I like it.")])

    assert calls == []
    assert "замало" in sent[0]["text"]
    sent.clear()
    bot.process_new_updates([make_message_update(LONG_TEXT)])  # still waiting for the text
    assert calls


def test_pack_text_uses_pack_words_and_is_linked_from_the_words_menu(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    words = [ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"слово{i}") for i in range(10)]

    sent.clear()
    bot.process_new_updates([make_message_update("🧱 Текст зі словами")])

    task_msg = next(m for m in sent if "Текст зі словами пакета" in m["text"])
    assert task_msg["text"].count("• word") == 8
    text = "This is my story. " + " ".join(w.english for w in words[:8]) + " " + LONG_TEXT
    sent.clear()
    bot.process_new_updates([make_message_update(text)])
    assert any(m["text"].startswith("📝 Оцінка") for m in sent)


def test_ai_failure_keeps_waiting_for_the_text(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot

    real = ctx.provider.review_writing
    down = [True]

    def flaky(*args):
        if down[0]:
            raise AIGenerationError("down")
        return real(*args)

    monkeypatch.setattr(ctx.provider, "review_writing", flaky)
    bot.process_new_updates([make_message_update(menu.WRITING_TOPIC_LABEL)])
    sent.clear()
    bot.process_new_updates([make_message_update(LONG_TEXT)])
    assert "Не вдалося перевірити" in sent[-1]["text"]

    down[0] = False
    sent.clear()
    bot.process_new_updates([make_message_update(LONG_TEXT)])
    assert any(m["text"].startswith("📝 Оцінка") for m in sent)


def test_menu_tap_while_waiting_for_a_text_leaves_writing(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update(menu.WRITING_TOPIC_LABEL)])

    sent.clear()
    bot.process_new_updates([make_message_update("🏠 Головне меню")])

    assert not any(m["text"].startswith("📝 Оцінка") for m in sent)
    assert _reply_labels(sent[-1]) == list(menu._MENUS[menu.MAIN_MENU].labels)


def test_writing_history_lists_texts(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update(menu.WRITING_TOPIC_LABEL)])
    bot.process_new_updates([make_message_update(LONG_TEXT)])

    sent.clear()
    bot.process_new_updates([make_message_update(menu.WRITING_HISTORY_LABEL)])

    assert "Мої тексти: 1" in sent[0]["text"] and "15/20" in sent[0]["text"]


# ----------------------------------------------------------------------
# professional terms (v1.1)
# ----------------------------------------------------------------------


def test_terms_section_is_in_the_main_menu_with_its_own_menu(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("/menu")])
    assert "💼 Терміни" in _reply_labels(sent[-1])

    sent.clear()
    bot.process_new_updates([make_message_update("💼 Терміни")])

    assert "Вивчено: 0 з 397" in sent[-1]["text"]
    assert _reply_labels(sent[-1]) == list(menu._MENUS[menu.TERMS_MENU].labels)


def _term_card_id(message) -> int:
    return int(_callbacks(message)[-1].rsplit(":", 1)[-1])


def test_term_cards_know_marks_learned_and_stale_taps_are_ignored(live_bot):
    from core.terms.repository import TermsRepository

    bot, ctx, sent, edits, answered = live_bot
    repo = TermsRepository(ctx.db)
    bot.process_new_updates([make_message_update(menu.TERMS_CARDS_LABEL)])
    first = _term_card_id(sent[-1])
    assert repo.get(first).term_en in sent[-1]["text"]

    bot.process_new_updates([make_callback_update(f"t:show:{first}")])
    assert repo.get(first).term_uk in edits[-1]["text"]

    sent.clear()
    bot.process_new_updates([make_callback_update(f"t:know:{first}")])
    bot.process_new_updates([make_callback_update(f"t:know:{first}")])  # double tap

    assert repo.get(first).status == "learned"
    assert len([m for m in sent if "▓" in m["text"] or "░" in m["text"]]) == 1  # only one next card
    assert repo.counts()[0] == 1


def test_term_translate_grades_spelling(live_bot):
    from core.terms.repository import TermsRepository

    bot, ctx, sent, edits, answered = live_bot
    repo = TermsRepository(ctx.db)
    bot.process_new_updates([make_message_update(menu.TERMS_TRANSLATE_LABEL)])
    from interfaces.telegram.handlers import terms as terms_handler

    current = repo.get(terms_handler._runtime[ctx.user.id]["queue"][0])
    assert current.native() in sent[-1]["text"]

    sent.clear()
    bot.process_new_updates([make_message_update(current.term_en)])
    assert sent[0]["text"].startswith("✅")

    nxt = repo.get(terms_handler._runtime[ctx.user.id]["queue"][0])
    sent.clear()
    bot.process_new_updates([make_message_update(nxt.term_en[:-1] + "x")])
    assert sent[0]["text"].startswith(("🟡", "❌"))
    assert terms_handler._runtime[ctx.user.id]["queue"][-1] == nxt.id


# ----------------------------------------------------------------------
# usage notes "💡 Різниця" (v1.1)
# ----------------------------------------------------------------------


def test_revealed_card_offers_the_usage_note_only_when_there_is_one(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w = ctx.vocab_repo.add_word(ctx.user.id, "say", "казати")
    ctx.vocab_repo.set_usage_note(w.id, "say — сказати щось; tell — сказати комусь.")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])

    bot.process_new_updates([make_callback_update(f"v:cards:show:{w.id}")])
    assert f"v:note:{w.id}" in _callbacks({"kwargs": edits[-1]["kwargs"]})

    sent.clear()
    bot.process_new_updates([make_callback_update(f"v:note:{w.id}")])
    assert sent[0]["text"].startswith("💡 say — казати") and "tell" in sent[0]["text"]


def test_card_without_a_note_has_no_note_button(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w = ctx.vocab_repo.add_word(ctx.user.id, "house", "дім")
    bot.process_new_updates([make_callback_update("v:mode:cards:en_uk")])
    bot.process_new_updates([make_callback_update(f"v:cards:show:{w.id}")])
    assert not any(c.startswith("v:note:") for c in _callbacks({"kwargs": edits[-1]["kwargs"]}))


def test_wrong_translation_offers_the_usage_note(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    w = ctx.vocab_repo.add_word(ctx.user.id, "borrow", "позичати (у когось)")
    ctx.vocab_repo.set_usage_note(w.id, "borrow — брати в борг; lend — давати в борг.")
    bot.process_new_updates([make_callback_update("v:mode:translate")])

    sent.clear()
    bot.process_new_updates([make_message_update("lend")])

    assert _callbacks(sent[0]) == [f"v:tr:ok:{w.id}", f"v:note:{w.id}"]


def test_added_word_keeps_the_ai_usage_note(live_bot, monkeypatch):
    from core.common.ai.provider import WordMaterial

    bot, ctx, sent, edits, answered = live_bot
    real = ctx.provider.generate_word_material

    def with_note(word, translation, count):
        return WordMaterial(real(word, translation, count).sentences, "steal — що вкрали; rob — кого пограбували.")

    monkeypatch.setattr(ctx.provider, "generate_word_material", with_note)
    bot.process_new_updates([make_message_update("✍️ Додати слово")])
    sent.clear()
    bot.process_new_updates([make_message_update("steal")])

    word = ctx.vocab_repo.find_word(ctx.user.id, "steal")
    assert word.usage_note.startswith("steal —")
    assert any("💡 steal —" in m["text"] for m in sent)
