"""End-to-end smoke tests that drive the REAL Telegram wiring (command
routing, callback-prefix routing, next-step-handler chains) through
telebot's own `process_new_updates`, instead of calling handler functions
directly. Only the network-facing bot methods are stubbed out; everything
else (DB, SRS, session/exercise logic) runs for real against a temp SQLite
file, with FakeProvider standing in for the Claude API. This is what proves
the bot works end-to-end before a real TELEGRAM_BOT_TOKEN exists ("test mode").
"""

import itertools

import pytest
import telebot

import config
from core.common import clock
from core.common.ai.fake_provider import FakeProvider
from core.game.repository import GameRepository
from core.vocab import exercises as vocab_exercises
from core.vocab import session as vocab_session
from interfaces.telegram.bot import build_context, register_all_handlers
from interfaces.telegram.handlers import game as game_handler
from interfaces.telegram.handlers import grammar as grammar_handler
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

    def fake_send_audio(chat_id, audio, **kwargs):
        bot.sent_audio.append({"chat_id": chat_id, "audio": audio, "kwargs": kwargs})

    bot.send_message = fake_send_message
    bot.edit_message_text = fake_edit_message_text
    bot.answer_callback_query = fake_answer_callback_query
    bot.send_audio = fake_send_audio

    ctx = build_context(bot, db_path=str(tmp_path / "integration.db"), provider=FakeProvider())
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
    assert len(sent) == 2  # word list + first flashcard

    session = ctx.vocab_repo.get_session_by_date(ctx.user.id, clock.today())
    word_ids = session.all_word_ids
    assert len(word_ids) == 6  # day 1: no history yet, all 6 words borrowed into "review"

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

    # re-invoking /today now offers a free practice repeat instead of restarting
    sent.clear()
    bot.process_new_updates([make_message_update("/today")])
    assert len(sent) == 1
    assert "вже пройдено" in sent[0]["text"]


def test_grammar_practice_reaches_mastery_after_five_correct(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr("interfaces.telegram.handlers.grammar.random.choice", lambda seq: "multiple_choice")

    bot.process_new_updates([make_message_update("/grammar")])
    topic = ctx.grammar_repo.get_current_topic()
    assert topic.title in sent[0]["text"]

    for _ in range(5):
        sent.clear()
        bot.process_new_updates([make_callback_update(f"g:practice:{topic.id}")])
        exercise = grammar_handler._active[ctx.user.id]["exercise"]
        assert exercise.exercise_type == "multiple_choice"
        bot.process_new_updates([make_callback_update(f"g:mc:0:{exercise.correct_index}")])
        assert any("Правильно" in m["text"] for m in sent)

    assert any("опановано" in m["text"].lower() for m in sent)
    assert ctx.grammar_repo.get_topic(topic.id).status == "mastered"


def test_grammar_wrong_answer_resets_streak(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr("interfaces.telegram.handlers.grammar.random.choice", lambda seq: "multiple_choice")

    bot.process_new_updates([make_message_update("/grammar")])
    topic = ctx.grammar_repo.get_current_topic()

    bot.process_new_updates([make_callback_update(f"g:practice:{topic.id}")])
    exercise = grammar_handler._active[ctx.user.id]["exercise"]
    wrong_index = 1 if exercise.correct_index == 0 else 0
    sent.clear()
    bot.process_new_updates([make_callback_update(f"g:mc:0:{wrong_index}")])
    assert any("Неправильно" in m["text"] for m in sent)
    assert ctx.grammar_repo.get_topic(topic.id).correct_streak == 0


def test_game_quick_round_records_stats(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for i in range(10):
        ctx.vocab_repo.add_word(ctx.user.id, f"w{i}", f"t{i}")

    bot.process_new_updates([make_message_update("/game")])
    bot.process_new_updates([make_callback_update("gm:menu:quick")])

    questions = game_handler._active[ctx.user.id]["questions"]
    assert len(questions) == 10
    for i, question in enumerate(questions):
        sent.clear()
        bot.process_new_updates([make_callback_update(f"gm:qr:{i}:{question.correct_index}")])

    assert any("завершено" in m["text"].lower() for m in sent)
    stats = ctx.game_repo.get_stats(ctx.user.id)
    assert stats.total_rounds == 1
    assert stats.best_score > 0


def test_game_guess_word_records_stats(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")

    bot.process_new_updates([make_message_update("/game")])
    bot.process_new_updates([make_callback_update("gm:menu:guess")])
    target = game_handler._active[ctx.user.id]["target_word"]

    sent.clear()
    bot.process_new_updates([make_message_update(target.english)])
    assert any("Правильно" in m["text"] for m in sent)

    bot.process_new_updates([make_callback_update("gm:guess:stop")])
    stats = ctx.game_repo.get_stats(ctx.user.id)
    assert stats.total_rounds == 1
    assert stats.best_score == 1


def test_notify_toggle_and_interval(live_bot):
    bot, ctx, sent, edits, answered = live_bot

    bot.process_new_updates([make_message_update("/notify")])
    assert "увімкнено" in sent[0]["text"]

    edits.clear()
    bot.process_new_updates([make_callback_update("n:toggle")])
    assert "вимкнено" in edits[0]["text"]

    bot.process_new_updates([make_callback_update("n:inc")])
    assert ctx.notif_repo.get_settings(ctx.user.id).interval_hours == 4


def test_notify_interval_is_clamped(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for _ in range(30):
        bot.process_new_updates([make_callback_update("n:inc")])
    assert ctx.notif_repo.get_settings(ctx.user.id).interval_hours == 24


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

    scheduler = NotificationScheduler(bot, ctx.user, ctx.notif_repo, ctx.vocab_repo, ctx.provider)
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

    scheduler = NotificationScheduler(bot, ctx.user, ctx.notif_repo, ctx.vocab_repo, ctx.provider)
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
    bot.process_new_updates([make_message_update("📚 Сьогодні")])
    assert any("Сьогодні" in m["text"] for m in sent)


def test_menu_button_interrupts_pending_grammar_answer(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr("interfaces.telegram.handlers.grammar.random.choice", lambda seq: "fill_blank")

    bot.process_new_updates([make_message_update("/grammar")])
    topic = ctx.grammar_repo.get_current_topic()
    bot.process_new_updates([make_callback_update(f"g:practice:{topic.id}")])
    assert grammar_handler._active[ctx.user.id]["exercise"].exercise_type == "fill_blank"

    sent.clear()
    # Tapping a menu button instead of answering must NOT be graded as a
    # wrong answer - it should silently navigate to grammar's own screen.
    bot.process_new_updates([make_message_update("📖 Граматика")])
    assert not any(("Правильно" in m["text"]) or ("Неправильно" in m["text"]) for m in sent)
    assert topic.title in sent[0]["text"]


def test_menu_button_interrupts_pending_vocab_write_step(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for i in range(6):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")

    bot.process_new_updates([make_message_update("/today")])
    for i in range(6):
        bot.process_new_updates([make_callback_update(f"v:fc:show:{i}")])
        bot.process_new_updates([make_callback_update(f"v:fc:next:{i}")])
    # now in the write-the-answer stage, a next_step_handler is pending

    sent.clear()
    bot.process_new_updates([make_message_update("🔔 Нагадування")])
    assert any("Нотифікації" in m["text"] for m in sent)


# ----------------------------------------------------------------------
# /practice: renamed "game", plus two new quick formats
# ----------------------------------------------------------------------


def test_practice_menu_offers_four_formats(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("/practice")])
    all_callback_data = [
        btn.callback_data
        for m in sent
        for row in (m["kwargs"].get("reply_markup").keyboard if m["kwargs"].get("reply_markup") else [])
        for btn in row
    ]
    assert "gm:menu:quick" in all_callback_data
    assert "gm:menu:guess" in all_callback_data
    assert "gm:menu:fillblank" in all_callback_data
    assert "gm:menu:truefalse" in all_callback_data


def test_game_command_still_works_as_alias(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("/game")])
    assert any("формат тренування" in m["text"].lower() for m in sent)


def test_practice_fill_blank_format(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")

    bot.process_new_updates([make_message_update("/practice")])
    bot.process_new_updates([make_callback_update("gm:menu:fillblank")])
    target = game_handler._active[ctx.user.id]["target_word"]

    sent.clear()
    bot.process_new_updates([make_message_update(target.english)])
    assert any("Правильно" in m["text"] for m in sent)

    bot.process_new_updates([make_callback_update("gm:fb:stop")])
    stats = ctx.game_repo.get_stats(ctx.user.id)
    assert stats.total_rounds == 1
    assert stats.best_score == 1


def test_practice_true_false_format(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    for i in range(10):
        ctx.vocab_repo.add_word(ctx.user.id, f"w{i}", f"t{i}")

    bot.process_new_updates([make_message_update("/practice")])
    bot.process_new_updates([make_callback_update("gm:menu:truefalse")])

    pairs = game_handler._active[ctx.user.id]["pairs"]
    assert len(pairs) == 10
    for i, pair in enumerate(pairs):
        sent.clear()
        answer = "1" if pair.is_correct else "0"
        bot.process_new_updates([make_callback_update(f"gm:tf:{i}:{answer}")])
        assert any("Правильно" in m["text"] for m in sent)

    stats = ctx.game_repo.get_stats(ctx.user.id)
    assert stats.total_rounds == 1
    assert stats.best_score == 10


# ----------------------------------------------------------------------
# /notify: configurable quiet hours
# ----------------------------------------------------------------------


def test_flashcard_pronunciation_button(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr(
        "interfaces.telegram.handlers.vocab.tts.synthesize_speech", lambda text, lang="en": b"FAKE_MP3"
    )
    for i in range(6):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")

    bot.process_new_updates([make_message_update("/today")])
    bot.process_new_updates([make_callback_update("v:fc:show:0")])

    bot.sent_audio.clear()
    bot.process_new_updates([make_callback_update("v:fc:say:0")])
    assert len(bot.sent_audio) == 1
    assert bot.sent_audio[0]["kwargs"].get("title") == "word0"


def test_flashcard_pronunciation_button_handles_tts_failure(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr(
        "interfaces.telegram.handlers.vocab.tts.synthesize_speech", lambda text, lang="en": None
    )
    for i in range(6):
        ctx.vocab_repo.add_word(ctx.user.id, f"word{i}", f"переклад{i}")

    bot.process_new_updates([make_message_update("/today")])
    bot.process_new_updates([make_callback_update("v:fc:show:0")])

    sent.clear()
    bot.process_new_updates([make_callback_update("v:fc:say:0")])
    assert len(bot.sent_audio) == 0
    assert any("не вдалося" in m["text"].lower() for m in sent)


def test_add_word_pronunciation_button(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    monkeypatch.setattr(
        "interfaces.telegram.handlers.vocab.tts.synthesize_speech", lambda text, lang="en": b"FAKE_MP3"
    )

    bot.process_new_updates([make_message_update("/add")])
    bot.process_new_updates([make_message_update("hello")])
    word = ctx.vocab_repo.get_word(1)
    assert word.english == "hello"

    bot.process_new_updates([make_callback_update(f"v:say:{word.id}")])
    assert len(bot.sent_audio) == 1


def test_notify_quiet_hours_adjustable_and_wraps(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("/notify")])

    settings = ctx.notif_repo.get_settings(ctx.user.id)
    assert settings.quiet_hours_start == 22  # default

    bot.process_new_updates([make_callback_update("n:qs_inc")])
    assert ctx.notif_repo.get_settings(ctx.user.id).quiet_hours_start == 23

    bot.process_new_updates([make_callback_update("n:qs_inc")])
    bot.process_new_updates([make_callback_update("n:qs_inc")])
    assert ctx.notif_repo.get_settings(ctx.user.id).quiet_hours_start == 1  # wraps past midnight
