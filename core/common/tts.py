"""Free text-to-speech via gTTS (the unofficial Google Translate TTS
endpoint) - no API key, no Anthropic tokens. Deliberately a plain function,
not part of the LLMProvider abstraction: it's not an LLM call and there is
only one implementation for now.
"""

import io
import logging

from gtts import gTTS

logger = logging.getLogger(__name__)


def synthesize_speech(text: str, lang: str = "en", slow: bool = False) -> bytes | None:
    """Returns MP3 bytes, or None if generation fails (network error etc.)
    so callers can show a friendly message instead of crashing. `slow`: the
    slowed-down reading (dictation's "🐢 Повільніше")."""
    try:
        buffer = io.BytesIO()
        gTTS(text=text, lang=lang, slow=slow).write_to_fp(buffer)
        return buffer.getvalue()
    except Exception:
        logger.exception("TTS generation failed for text=%r", text)
        return None
