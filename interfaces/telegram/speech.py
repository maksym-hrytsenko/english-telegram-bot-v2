"""Sends spoken text (word pronunciation, dictation) to a chat.

Speech goes out as a *voice* message, not as an audio file: Telegram clients
treat audio files in a chat as a music playlist, so when one finished the
player went on to play every earlier word's audio - it looked as if the bot
had voiced all the previous words by itself. Voice messages are not chained
like that, so one tap plays exactly one word.
"""

import io
import logging
import threading
import time

from telebot.apihelper import ApiTelegramException

from core.common import tts

logger = logging.getLogger(__name__)

# A second tap on the same button within this window is ignored.
DEBOUNCE_SECONDS = 2.0

_last_tap: dict[tuple[int, str], float] = {}
_lock = threading.Lock()


def is_repeat_tap(chat_id: int, key: str, now: float | None = None) -> bool:
    """True for a repeated tap on the same button (same chat, same callback
    data) within DEBOUNCE_SECONDS; the first tap is recorded and returns False."""
    now = time.monotonic() if now is None else now
    with _lock:
        for stale in [k for k, at in _last_tap.items() if now - at >= DEBOUNCE_SECONDS]:
            del _last_tap[stale]
        if (chat_id, key) in _last_tap:
            return True
        _last_tap[(chat_id, key)] = now
        return False


def send_speech(bot, chat_id: int, text: str, caption: str | None = None, slow: bool = False) -> bool:
    """Speaks `text` into the chat as one voice message. Returns False when
    speech could not be generated (the caller tells the user)."""
    audio = tts.synthesize_speech(text, slow=slow)
    if audio is None:
        return False
    buffer = io.BytesIO(audio)
    buffer.name = "speech.mp3"
    try:
        bot.send_voice(chat_id, buffer, caption=caption)
    except ApiTelegramException as error:
        # the user's privacy settings forbid voice messages: an audio file still plays
        if "VOICE_MESSAGES_FORBIDDEN" not in str(error):
            raise
        logger.info("Voice messages are forbidden in chat %s, sending an audio file", chat_id)
        buffer.seek(0)
        bot.send_audio(chat_id, buffer, title=caption or "")
    return True
