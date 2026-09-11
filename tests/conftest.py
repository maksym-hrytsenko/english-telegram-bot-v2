import pytest

from core.common.storage.db import Database
from core.common.storage.users import get_or_create_singleton_user


@pytest.fixture
def db(tmp_path):
    database = Database(str(tmp_path / "test.db"))
    database.init_schema()
    get_or_create_singleton_user(database, telegram_id=1)  # words.user_id=1 used throughout the tests
    return database
