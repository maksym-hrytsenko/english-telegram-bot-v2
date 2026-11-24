import pytest

from core.common import i18n

from core.common.storage.db import Database
from core.common.storage.users import get_or_create_singleton_user


@pytest.fixture
def db(tmp_path):
    database = Database(str(tmp_path / "test.db"))
    database.init_schema()
    get_or_create_singleton_user(database, telegram_id=1)  # words.user_id=1 used throughout the tests
    return database


@pytest.fixture(autouse=True)
def reset_language():
    """The current-language provider is process-global (BotContext installs
    one); a test that switched it must not leak the language into the next one."""
    yield
    i18n.set_current_language_provider(i18n._bound_user_language)


@pytest.fixture(autouse=True)
def reset_speech_state():
    """The "🔊" debounce and the speech cache are process-global: one test's
    taps and generated audio must not affect the next one."""
    from core.common import tts
    from interfaces.telegram import speech

    speech._last_tap.clear()
    tts._cache.clear()
    yield
