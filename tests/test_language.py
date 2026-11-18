"""Learning language (SPEC.md 5.1): first-start choice, change in settings,
fallbacks, migration of an old database."""

import json
import sqlite3

import pytest
import telebot

import config
from core.common import i18n
from core.common.ai.fake_provider import FakeProvider
from core.common.storage.db import Database
from core.common.storage.users import get_or_create_singleton_user
from interfaces.telegram import menu
from interfaces.telegram.bot import build_context, register_all_handlers
from tests.test_bot_integration import TEST_USER_ID, make_callback_update, make_message_update


@pytest.fixture
def new_user_bot(tmp_path, monkeypatch):
    """A bot whose user hasn't chosen a language yet (fresh database)."""
    monkeypatch.setattr(config, "ALLOWED_TELEGRAM_USER_ID", TEST_USER_ID)
    bot = telebot.TeleBot("123456:TEST-TOKEN", parse_mode=None, threaded=False)
    sent, edits = [], []
    counter = iter(range(10_000, 99_999))

    def fake_send_message(chat_id, text=None, **kwargs):
        sent.append({"text": text, "kwargs": kwargs})
        return telebot.types.Message.de_json(
            {"message_id": next(counter), "date": 0, "chat": {"id": chat_id, "type": "private"},
             "from": {"id": 999, "is_bot": True, "first_name": "Bot"}, "text": text or ""}
        )

    bot.send_message = fake_send_message
    bot.edit_message_text = lambda text, **kw: edits.append({"text": text, "kwargs": kw})
    bot.answer_callback_query = lambda *a, **k: None
    ctx = build_context(bot, db_path=str(tmp_path / "lang.db"), provider=FakeProvider())
    register_all_handlers(ctx)
    return bot, ctx, sent, edits


def _labels(message):
    return [b["text"] if isinstance(b, dict) else b.text for row in message["kwargs"]["reply_markup"].keyboard for b in row]


def test_first_start_asks_the_language_before_anything_else(new_user_bot):
    bot, ctx, sent, edits = new_user_bot
    assert ctx.user.language is None

    bot.process_new_updates([make_message_update("/start")])

    assert len(sent) == 1
    assert [b.callback_data for row in sent[0]["kwargs"]["reply_markup"].keyboard for b in row] == ["lang:uk", "lang:ru"]


def test_choosing_russian_saves_it_and_shows_the_menu_in_russian(new_user_bot):
    bot, ctx, sent, edits = new_user_bot
    bot.process_new_updates([make_message_update("/start")])
    sent.clear()

    bot.process_new_updates([make_callback_update("lang:ru")])

    assert ctx.user.language == "ru"
    assert get_or_create_singleton_user(ctx.db, TEST_USER_ID).language == "ru"
    # onboarding goes on with the levels of words (in Russian already), then the menu
    assert "Уровни слов" in sent[-1]["text"]
    bot.process_new_updates([make_callback_update("lvl:done:o")])
    labels = _labels(sent[-1])
    assert labels == [i18n.tr(l, "ru") for l in menu._MENUS[menu.MAIN_MENU].labels]
    assert "⚙️ Настройки" in labels and "⚙️ Налаштування" not in labels


def test_a_russian_menu_label_navigates_like_the_ukrainian_one(new_user_bot):
    bot, ctx, sent, edits = new_user_bot
    ctx.set_language("ru")
    ru_label = i18n.tr("⚙️ Налаштування", "ru")
    assert ru_label != "⚙️ Налаштування"

    assert menu.navigation_action(ru_label) == "settings"
    assert menu.navigation_action("⚙️ Налаштування") == "settings"


def test_language_can_be_changed_any_time_and_progress_is_kept(new_user_bot):
    bot, ctx, sent, edits = new_user_bot
    ctx.set_language("uk")
    word = ctx.vocab_repo.add_word(ctx.user.id, "hello", "привіт")
    ctx.vocab_repo.set_learned(word.id, True)
    ctx.motivation_repo.record_activity(ctx.user.id)

    bot.process_new_updates([make_message_update("⚙️ Налаштування")])
    assert _labels(sent[-1]) == list(menu._MENUS[menu.SETTINGS_MENU].labels)
    bot.process_new_updates([make_message_update("🌐 Мова навчання")])
    assert "✅ Українська" in [b.text for row in sent[-1]["kwargs"]["reply_markup"].keyboard for b in row]
    bot.process_new_updates([make_callback_update("lang:ru")])

    assert ctx.lang == "ru"
    assert ctx.vocab_repo.get_word(word.id).is_learned
    assert ctx.motivation_repo.active_days(ctx.user.id)


def test_old_database_user_keeps_ukrainian_without_being_asked(tmp_path):
    path = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, telegram_id INTEGER UNIQUE NOT NULL, "
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP);"
        "INSERT INTO users (id, telegram_id) VALUES (1, 42);"
    )
    conn.commit()
    conn.close()

    db = Database(path)
    db.init_schema()
    db.init_schema()  # idempotent

    assert get_or_create_singleton_user(db, 42).language == "uk"


def test_tr_falls_back_to_ukrainian_and_logs_once(caplog, monkeypatch):
    monkeypatch.setitem(i18n.catalog.__wrapped__.__globals__, "_missing_logged", set())
    i18n.catalog.cache_clear()
    with caplog.at_level("WARNING"):
        assert i18n.tr("Текст, якого точно немає в каталозі", "ru") == "Текст, якого точно немає в каталозі"
        i18n.tr("Текст, якого точно немає в каталозі", "ru")
    assert sum("No ru translation" in r.message for r in caplog.records) == 1


def test_pick_prefers_the_language_and_falls_back_to_ukrainian():
    assert i18n.pick({"uk": "привіт", "ru": "привет"}, "ru", "word", "hi") == "привет"
    assert i18n.pick({"uk": "привіт", "ru": None}, "ru", "word", "hi") == "привіт"
    assert i18n.pick({"uk": "привіт"}, "de", "word", "hi") == "привіт"  # unknown -> default


def test_every_ui_text_has_a_russian_translation_with_the_same_placeholders():
    import re

    from scripts import i18n_catalog

    assert i18n_catalog.missing("ru") == []
    ru = i18n.catalog("ru")
    placeholders = lambda s: sorted(re.findall(r"\{[^{}]*\}", s))  # noqa: E731
    assert [k for k, v in ru.items() if placeholders(k) != placeholders(v)] == []


def test_russian_user_sees_russian_bot_texts(new_user_bot):
    bot, ctx, sent, edits = new_user_bot
    ctx.set_language("ru")
    sent.clear()

    bot.process_new_updates([make_message_update("/today")])

    assert "0 новых + 0 выученных" in sent[0]["text"]
    assert "Выбери режим изучения:" in sent[1]["text"]


def test_russian_user_adds_a_word_and_sees_and_keeps_russian(new_user_bot):
    bot, ctx, sent, edits = new_user_bot
    ctx.set_language("ru")
    bot.process_new_updates([make_message_update(i18n.tr("✍️ Додати слово", "ru"))])
    sent.clear()

    bot.process_new_updates([make_message_update("apple")])

    added = next(m["text"] for m in sent if m["text"].startswith("✅ Добавлено"))
    assert "перевод: apple" in added and "Предложение 1 со словом" in added
    word = ctx.vocab_repo.find_word(ctx.user.id, "apple")
    assert word.translation == "перевод: apple"
    ctx.set_language("uk")
    assert ctx.vocab_repo.find_word(ctx.user.id, "apple").translation == "переклад: apple"


def test_generated_practice_tasks_are_stored_with_their_russian_fields(db):
    from core.common.ai.fake_provider import FakeProvider
    from core.practice import pool
    from core.practice.repository import PracticeRepository

    repo = PracticeRepository(db, lang="ru")
    task = pool.generate(repo, FakeProvider(), "dictation")[0]

    assert task.payload["uk"].startswith("[ru] ")
    repo.lang = "uk"
    assert not repo.get_task(task.id).payload["uk"].startswith("[ru]")
