import sqlite3
from pathlib import Path

import config
from interfaces.telegram.bot import resolve_db_path


def _make_real_db(path, marker):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("INSERT INTO t VALUES (?)", (marker,))
    conn.commit()
    conn.close()


def test_normal_mode_returns_real_path_unchanged(tmp_path, monkeypatch):
    real = tmp_path / "lexi.db"
    monkeypatch.setattr(config, "TEST_MODE", False)
    monkeypatch.setattr(config, "DB_PATH", str(real))
    assert resolve_db_path() == str(real)
    assert not real.exists()  # normal mode never touches/creates anything itself


def test_test_mode_copies_real_db_into_a_separate_file(tmp_path, monkeypatch):
    real = tmp_path / "lexi.db"
    _make_real_db(real, "original")
    monkeypatch.setattr(config, "TEST_MODE", True)
    monkeypatch.setattr(config, "DB_PATH", str(real))

    result_path = resolve_db_path()

    assert result_path != str(real)
    conn = sqlite3.connect(result_path)
    assert conn.execute("SELECT v FROM t").fetchone()[0] == "original"
    conn.close()
    # the real file must be untouched
    conn = sqlite3.connect(real)
    assert conn.execute("SELECT v FROM t").fetchone()[0] == "original"
    conn.close()


def test_test_mode_resets_the_copy_on_every_call(tmp_path, monkeypatch):
    real = tmp_path / "lexi.db"
    _make_real_db(real, "state-1")
    monkeypatch.setattr(config, "TEST_MODE", True)
    monkeypatch.setattr(config, "DB_PATH", str(real))

    test_path = resolve_db_path()
    conn = sqlite3.connect(test_path)
    conn.execute("UPDATE t SET v = ?", ("modified-during-test",))
    conn.commit()
    conn.close()

    # simulate restarting the bot in test mode: the copy is recreated from
    # the (untouched) real db, discarding whatever the test run changed
    test_path_again = resolve_db_path()
    conn = sqlite3.connect(test_path_again)
    assert conn.execute("SELECT v FROM t").fetchone()[0] == "state-1"
    conn.close()


def test_test_mode_without_a_real_db_yet_starts_empty(tmp_path, monkeypatch):
    real = tmp_path / "lexi.db"  # never created
    monkeypatch.setattr(config, "TEST_MODE", True)
    monkeypatch.setattr(config, "DB_PATH", str(real))

    test_path = resolve_db_path()
    assert not Path(test_path).exists()
