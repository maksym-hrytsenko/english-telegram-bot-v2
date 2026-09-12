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
ALLOWED_TELEGRAM_USER_ID = _get_int("ALLOWED_TELEGRAM_USER_ID")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
LLM_MODEL = os.getenv("LLM_MODEL", "claude-haiku-4-5-20251001").strip()
DB_PATH = os.getenv("DB_PATH", "./data/lexi.db").strip()
TIMEZONE = os.getenv("TIMEZONE", "Europe/Prague").strip()
OLD_WORDS_DIR = os.getenv("OLD_WORDS_DIR", "./import").strip()
TEST_MODE = os.getenv("TEST_MODE", "false").strip().lower() in ("1", "true", "yes")
