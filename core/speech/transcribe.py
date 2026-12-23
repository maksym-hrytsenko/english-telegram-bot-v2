"""Speech to text for voice messages: local Whisper (faster-whisper), free.

The model runs in a child process that exits after each message, so its
memory (~150-300 MB) is given back at once: the bot shares a small server
with other bots. One transcription at a time. The model is downloaded on the
first use into WHISPER_DIR. `python -m core.speech.transcribe <file>` is the
child: it prints {"text": "..."} as JSON.
"""

import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

import config

logger = logging.getLogger(__name__)

MAX_SECONDS = 120  # longer voice messages are refused before any work
TIMEOUT = 180
# Whisper tends to "fix" what it hears; a prompt with learner-style mistakes
# makes it keep them, so the review sees what was really said.
_PROMPT = "Um, yesterday I goed to the shop and buyed two breads, because I have no food since two days."

_lock = threading.Lock()


class TranscriptionError(Exception):
    pass


def transcribe(audio: bytes, suffix: str = ".ogg") -> str:
    """The English text of a voice message. Raises TranscriptionError."""
    model_dir = Path(config.WHISPER_DIR)
    model_dir.mkdir(parents=True, exist_ok=True)
    path = model_dir / f"voice-{threading.get_ident()}{suffix}"
    with _lock:
        try:
            path.write_bytes(audio)
            result = subprocess.run(
                [sys.executable, "-m", "core.speech.transcribe", str(path)],
                capture_output=True, text=True, timeout=TIMEOUT,
                cwd=Path(__file__).resolve().parents[2],
            )
        except subprocess.TimeoutExpired as error:
            raise TranscriptionError("timeout") from error
        finally:
            path.unlink(missing_ok=True)
    if result.returncode != 0:
        logger.error("Transcription failed: %s", result.stderr[-2000:])
        raise TranscriptionError("worker failed")
    try:
        return str(json.loads(result.stdout.strip().splitlines()[-1])["text"]).strip()
    except (ValueError, KeyError, IndexError) as error:
        raise TranscriptionError("bad worker output") from error


def _main(path: str) -> None:
    from faster_whisper import WhisperModel  # heavy: only in the child process

    model = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8", cpu_threads=1,
                         download_root=config.WHISPER_DIR)
    segments, _ = model.transcribe(path, language="en", beam_size=1, vad_filter=True,
                                   condition_on_previous_text=False, initial_prompt=_PROMPT)
    text = " ".join(segment.text.strip() for segment in segments)
    print(json.dumps({"text": text}, ensure_ascii=False))


if __name__ == "__main__":
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    _main(sys.argv[1])
