from core.common.tts import synthesize_speech


def test_synthesize_speech_returns_none_for_empty_text():
    # gTTS rejects empty input synchronously (no network call), exercising
    # the same error path a network failure would take.
    assert synthesize_speech("") is None
