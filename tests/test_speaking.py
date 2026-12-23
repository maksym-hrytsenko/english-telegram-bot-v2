import itertools
from types import SimpleNamespace

import telebot

from core.speech import transcribe as stt
from core.speech.models import speech_review_from_dict
from tests.test_bot_integration import TEST_USER_ID, live_bot, make_message_update  # noqa: F401 (fixture)

_ids = itertools.count(10_000)


def make_voice_update(duration: int = 5):
    return telebot.types.Update.de_json({
        "update_id": next(_ids),
        "message": {
            "message_id": next(_ids),
            "date": 0,
            "chat": {"id": TEST_USER_ID, "type": "private"},
            "from": {"id": TEST_USER_ID, "is_bot": False, "first_name": "Test"},
            "voice": {"file_id": "voice-1", "file_unique_id": "u1", "duration": duration},
        },
    })


def _fake_voice(bot, monkeypatch, text):
    calls = []
    bot.get_file = lambda file_id: SimpleNamespace(file_path=f"voice/{file_id}.oga")
    bot.download_file = lambda path: b"OggS-audio"

    def fake_transcribe(audio, suffix=".ogg"):
        calls.append(audio)
        return text

    monkeypatch.setattr(stt, "transcribe", fake_transcribe)
    return calls


def test_speech_review_from_dict_drops_junk():
    review = speech_review_from_dict({
        "summary": "Добре.",
        "errors": [{"fragment": "I goed", "correction": "I went", "explanation": "go — неправильне"}, {"x": 1}],
        "natural": "I went to the shop.",
    })
    assert review.summary == "Добре." and len(review.errors) == 1 and review.natural == "I went to the shop."
    assert speech_review_from_dict({"foo": 1}) is None
    assert speech_review_from_dict([]) is None


def test_claude_review_speech_marks_recognised_speech(monkeypatch):
    from core.common.ai.claude_provider import ClaudeProvider

    provider = ClaudeProvider(api_key="test-key-never-used", model="test-model")
    seen = {}

    def fake(system, user, max_tokens=1024, temperature=None):
        seen.update(system=system, user=user)
        return {"summary": "ok", "errors": [], "natural": "Fine."}

    monkeypatch.setattr(provider, "_complete_json", fake)
    review = provider.review_speech("I am agree with you", spoken=True)
    assert review.natural == "Fine."
    assert "I am agree with you" in seen["user"] and "розпізнавання голосу" in seen["user"]
    assert "не заміняй його іншим словом" in seen["system"]


def test_speaking_mode_reviews_typed_text(live_bot):
    bot, ctx, sent, edits, answered = live_bot
    bot.process_new_updates([make_message_update("/speak")])
    assert "Говоріння" in sent[-1]["text"]
    sent.clear()
    bot.process_new_updates([make_message_update("Yesterday I goed to the shop")])
    texts = [m["text"] for m in sent]
    assert any("Помилки (1)" in t for t in texts)
    assert any("Природніше" in t and "Yesterday I goed" in t for t in texts)
    sent.clear()
    bot.process_new_updates([make_message_update("And today I stay home")])  # the mode keeps listening
    assert any("Помилки" in m["text"] for m in sent)


def test_voice_without_a_waiting_mode_is_reviewed(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    calls = _fake_voice(bot, monkeypatch, "I am agree with you")
    bot.process_new_updates([make_voice_update()])
    texts = [m["text"] for m in sent]
    assert calls == [b"OggS-audio"]
    assert "🎙 Розпізнано: «I am agree with you»" in texts
    assert any("Природніше" in t for t in texts)


def test_voice_answers_the_mode_waiting_for_text(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    spoken = " ".join(["I like reading books in the evening with a cup of tea"] * 3)
    _fake_voice(bot, monkeypatch, spoken)
    bot.process_new_updates([make_message_update("/write")])
    bot.process_new_updates([make_message_update("🧱 Текст зі словами пакета")])
    sent.clear()
    bot.process_new_updates([make_voice_update()])
    texts = [m["text"] for m in sent]
    assert any(t.startswith("🎙 Розпізнано") for t in texts)
    assert any("Оцінка:" in t for t in texts)  # graded by the writing mode, not by speaking
    assert not any("Природніше" in t for t in texts)


def test_too_long_voice_is_refused_before_any_work(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    calls = _fake_voice(bot, monkeypatch, "never")
    bot.process_new_updates([make_voice_update(duration=stt.MAX_SECONDS + 1)])
    assert calls == []
    assert "задовге" in sent[-1]["text"]


def test_voice_from_a_stranger_is_not_transcribed(live_bot, monkeypatch):
    bot, ctx, sent, edits, answered = live_bot
    calls = _fake_voice(bot, monkeypatch, "never")
    update = make_voice_update()
    update.message.from_user.id = 424242
    update.message.chat.id = 424242
    bot.process_new_updates([update])
    assert calls == []
