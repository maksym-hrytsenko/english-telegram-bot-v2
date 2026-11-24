"""Free text-to-speech via gTTS (the unofficial Google Translate TTS
endpoint) - no API key, no Anthropic tokens. Deliberately a plain function,
not part of the LLMProvider abstraction: it's not an LLM call and there is
only one implementation for now.
"""

import io
import logging
import threading
from collections import OrderedDict

from gtts import gTTS

logger = logging.getLogger(__name__)

# Generated speech is kept in memory, so a word voiced again is not
# generated again. Failures are not cached: the next tap retries.
CACHE_SIZE = 256
_cache: OrderedDict[tuple[str, str, bool], bytes] = OrderedDict()
_cache_lock = threading.Lock()


def synthesize_speech(text: str, lang: str = "en", slow: bool = False) -> bytes | None:
    """Returns MP3 bytes, or None if generation fails (network error etc.)
    so callers can show a friendly message instead of crashing. `slow`: the
    slowed-down reading (dictation's "🐢 Повільніше")."""
    key = (text, lang, slow)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    try:
        buffer = io.BytesIO()
        gTTS(text=text, lang=lang, slow=slow).write_to_fp(buffer)
        audio = buffer.getvalue()
    except Exception:
        logger.exception("TTS generation failed for text=%r", text)
        return None
    with _cache_lock:
        _cache[key] = audio
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return audio
