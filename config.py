import os

from dotenv import load_dotenv

load_dotenv()


def _get_int(name: str) -> int | None:
    value = os.getenv(name, "").strip()
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()


def _get_int_list(name: str) -> frozenset[int]:
    values = set()
    for part in os.getenv(name, "").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            values.add(int(part))
    return frozenset(values)


# The owner: always allowed, approves access requests of other people.
ALLOWED_TELEGRAM_USER_ID = _get_int("ALLOWED_TELEGRAM_USER_ID")
# More people allowed without asking (comma-separated Telegram ids). Others
# can also be let in by the owner from the bot itself (an access request).
ALLOWED_TELEGRAM_USER_IDS = _get_int_list("ALLOWED_TELEGRAM_USER_IDS")
# true: anyone who finds the bot can use it (no approval).
OPEN_ACCESS = os.getenv("OPEN_ACCESS", "false").strip().lower() in ("1", "true", "yes")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
LLM_MODEL = os.getenv("LLM_MODEL", "claude-haiku-4-5-20251001").strip()
DB_PATH = os.getenv("DB_PATH", "./data/lexi.db").strip()
TIMEZONE = os.getenv("TIMEZONE", "Europe/Prague").strip()
OLD_WORDS_DIR = os.getenv("OLD_WORDS_DIR", "./import").strip()
TEST_MODE = os.getenv("TEST_MODE", "false").strip().lower() in ("1", "true", "yes")

# Voice messages (core/speech/transcribe.py): local Whisper, downloaded on first use.
# base.en is a fair trade of accuracy and memory for a small server; tiny.en is lighter.
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "base.en").strip()
WHISPER_DIR = os.getenv("WHISPER_DIR", "./data/whisper").strip()

# Lexi Reader link (SPEC.md 5.4): the HTTP endpoint the reading app sends words
# to. Off unless READER_API_PORT is set; it listens on localhost behind a TLS
# reverse proxy (deploy/Caddyfile.reader). READER_API_PUBLIC_URL is what /reader
# tells the user to enter in the app.
READER_API_HOST = os.getenv("READER_API_HOST", "127.0.0.1").strip()
READER_API_PORT = _get_int("READER_API_PORT")
READER_API_PUBLIC_URL = os.getenv("READER_API_PUBLIC_URL", "").strip().rstrip("/")
# Who may link Lexi Reader (comma-separated Telegram ids). Empty: only the
# owner (ALLOWED_TELEGRAM_USER_ID). Other bot users can't get a key, and a key
# only works together with its owner's Telegram id (X-Telegram-User-Id).
READER_ALLOWED_TELEGRAM_IDS = _get_int_list("READER_ALLOWED_TELEGRAM_IDS")


def reader_allowed_telegram_ids() -> frozenset[int]:
    if READER_ALLOWED_TELEGRAM_IDS:
        return READER_ALLOWED_TELEGRAM_IDS
    return frozenset({ALLOWED_TELEGRAM_USER_ID}) if ALLOWED_TELEGRAM_USER_ID is not None else frozenset()
