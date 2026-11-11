import json
import sqlite3

import pytest

from core.common.storage.db import Database
from core.vocab import notes
from core.vocab.repository import VocabRepository


def _write(tmp_path, items, name="a.json"):
    (tmp_path / name).write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def test_shipped_notes_are_valid():
    loaded = notes.load_all()
    assert len(loaded) > 300
    assert all(len(n) > 20 for n in loaded.values())
    assert "borrow" in loaded and "lend" in loaded["borrow"]


def test_sync_sets_notes_case_insensitively_and_is_idempotent(db, tmp_path):
    repo = VocabRepository(db)
    w = repo.add_word(1, "Say", "казати")
    repo.add_word(1, "house", "дім")
    path = _write(tmp_path, [{"word": "say", "note": "say — сказати щось; tell — сказати комусь."}])

    assert notes.sync_content(repo, 1, path) == 1
    assert notes.sync_content(repo, 1, path) == 0
    assert repo.get_word(w.id).usage_note.startswith("say —")


def test_bad_notes_file_is_rejected_but_does_not_stop_the_bot(db, tmp_path):
    with pytest.raises(notes.ContentError):
        notes.load_file(_write(tmp_path, [{"word": "say"}]) / "a.json")
    assert notes.sync_content(VocabRepository(db), 1, tmp_path) == 0


def test_duplicate_word_in_a_file_is_rejected(tmp_path):
    path = _write(tmp_path, [{"word": "say", "note": "x" * 30}, {"word": "Say", "note": "y" * 30}]) / "a.json"
    with pytest.raises(notes.ContentError):
        notes.load_file(path)


def test_old_database_gets_the_usage_note_column(tmp_path):
    path = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE words (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, english TEXT NOT NULL, "
        "translation TEXT NOT NULL, example TEXT, status TEXT NOT NULL DEFAULT 'new', "
        "interval INTEGER NOT NULL DEFAULT 0, ease_factor REAL NOT NULL DEFAULT 2.5, "
        "repetitions INTEGER NOT NULL DEFAULT 0, due_date DATE, last_reviewed_at DATETIME, "
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, learned_at DATETIME);"
        "INSERT INTO words (user_id, english, translation) VALUES (1, 'old', 'старе');"
    )
    conn.commit()
    conn.close()

    Database(path).init_schema()

    word = VocabRepository(Database(path)).find_word(1, "old")
    assert word.usage_note is None
