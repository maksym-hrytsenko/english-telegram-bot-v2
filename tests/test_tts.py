from core.common import tts
from core.common.tts import synthesize_speech


def test_synthesize_speech_returns_none_for_empty_text():
    # gTTS rejects empty input synchronously (no network call), exercising
    # the same error path a network failure would take.
    assert synthesize_speech("") is None


class _CountingTTS:
    calls = 0

    def __init__(self, text, lang, slow):
        type(self).calls += 1
        self.text = text

    def write_to_fp(self, fp):
        fp.write(f"MP3:{self.text}".encode())


def test_synthesize_speech_generates_each_text_once(monkeypatch):
    _CountingTTS.calls = 0
    monkeypatch.setattr(tts, "gTTS", _CountingTTS)
    assert synthesize_speech("hello") == b"MP3:hello"
    assert synthesize_speech("hello") == b"MP3:hello"
    assert _CountingTTS.calls == 1
    synthesize_speech("hello", slow=True)  # the slow reading is a different audio
    assert _CountingTTS.calls == 2


def test_synthesize_speech_does_not_cache_failures(monkeypatch):
    def failing(*args, **kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(tts, "gTTS", failing)
    assert synthesize_speech("hello") is None
    monkeypatch.setattr(tts, "gTTS", _CountingTTS)
    assert synthesize_speech("hello") == b"MP3:hello"
