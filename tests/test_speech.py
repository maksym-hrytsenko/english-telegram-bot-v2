import pytest
from telebot.apihelper import ApiTelegramException

from interfaces.telegram import speech


class _Bot:
    def __init__(self, voice_error=None):
        self.voices, self.audios = [], []
        self.voice_error = voice_error

    def send_voice(self, chat_id, voice, **kwargs):
        if self.voice_error:
            raise self.voice_error
        self.voices.append((chat_id, voice.read(), kwargs))

    def send_audio(self, chat_id, audio, **kwargs):
        self.audios.append((chat_id, audio.read(), kwargs))


def _api_error(description):
    return ApiTelegramException("sendVoice", None, {"error_code": 400, "description": description})


@pytest.fixture(autouse=True)
def fake_speech(monkeypatch):
    monkeypatch.setattr("core.common.tts.synthesize_speech", lambda text, lang="en", slow=False: f"MP3:{text}".encode())


def test_send_speech_sends_one_voice_message():
    bot = _Bot()
    assert speech.send_speech(bot, 1, "hello", caption="hello")
    assert bot.voices == [(1, b"MP3:hello", {"caption": "hello"})]
    assert bot.audios == []


def test_send_speech_falls_back_to_audio_when_voice_messages_are_forbidden():
    bot = _Bot(voice_error=_api_error("Bad Request: VOICE_MESSAGES_FORBIDDEN"))
    assert speech.send_speech(bot, 1, "hello", caption="hello")
    assert bot.audios == [(1, b"MP3:hello", {"title": "hello"})]


def test_send_speech_reraises_other_telegram_errors():
    bot = _Bot(voice_error=_api_error("Bad Request: chat not found"))
    with pytest.raises(ApiTelegramException):
        speech.send_speech(bot, 1, "hello")


def test_send_speech_reports_failed_generation(monkeypatch):
    monkeypatch.setattr("core.common.tts.synthesize_speech", lambda text, lang="en", slow=False: None)
    bot = _Bot()
    assert not speech.send_speech(bot, 1, "hello")
    assert bot.voices == [] and bot.audios == []


def test_repeat_tap_is_ignored_only_within_the_window():
    assert not speech.is_repeat_tap(1, "v:say:5", now=100.0)
    assert speech.is_repeat_tap(1, "v:say:5", now=100.5)
    assert not speech.is_repeat_tap(1, "v:say:6", now=100.5)  # another word
    assert not speech.is_repeat_tap(2, "v:say:5", now=100.5)  # another chat
    assert not speech.is_repeat_tap(1, "v:say:5", now=100.0 + speech.DEBOUNCE_SECONDS)
