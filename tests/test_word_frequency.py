import json
import sqlite3

from core.common.storage.db import Database
from core.vocab import frequency
from core.vocab.repository import VocabRepository
from core.vocab.session import build_daily_pack


def test_shipped_frequency_file_is_valid():
    data = frequency.load()
    assert len(data) > 5000
    assert all(0 <= v <= 8 for v in data.values())
    assert data["patience"] > data["abate"]


def test_pack_takes_common_words_before_rare_alphabetical_ones(db, tmp_path):
    repo = VocabRepository(db)
    for english in ["abate", "abduct", "abide", "house", "water", "patience"]:
        repo.add_word(1, english, "x")
    path = tmp_path / "freq.json"
    path.write_text(json.dumps({"abate": 2.7, "abduct": 2.5, "abide": 2.9, "house": 5.6, "water": 5.5, "patience": 4.2}))
    frequency.sync_content(repo, 1, path)

    new_words, _ = build_daily_pack(repo, 1)

    assert {w.english for w in new_words[:2]} == {"house", "water"}  # same band, any order
    assert new_words[2].english == "patience"
    assert {w.english for w in new_words[3:]} == {"abate", "abduct", "abide"}


def test_hand_added_words_without_frequency_come_first_in_order_added(db, tmp_path):
    repo = VocabRepository(db)
    repo.add_word(1, "house", "дім")
    mine1 = repo.add_word(1, "serendipity", "щаслива випадковість")
    mine2 = repo.add_word(1, "gaslight", "газлайтити")
    path = tmp_path / "freq.json"
    path.write_text(json.dumps({"house": 5.6}))
    frequency.sync_content(repo, 1, path)

    new_words, _ = build_daily_pack(repo, 1)

    assert [w.id for w in new_words[:2]] == [mine1.id, mine2.id]


def test_order_inside_a_frequency_band_is_not_alphabetical_but_stable(db, tmp_path):
    repo = VocabRepository(db)
    words = [repo.add_word(1, f"w{i:03d}", "x") for i in range(60)]
    path = tmp_path / "freq.json"
    path.write_text(json.dumps({w.english: 3.0 for w in words}))
    frequency.sync_content(repo, 1, path)

    first, _ = build_daily_pack(repo, 1)
    second, _ = build_daily_pack(repo, 1)

    assert [w.id for w in first] == [w.id for w in second]
    assert [w.id for w in first] != [w.id for w in words[:10]]


def test_sync_is_idempotent_and_matches_case_insensitively(db, tmp_path):
    repo = VocabRepository(db)
    repo.add_word(1, "House", "дім")
    path = tmp_path / "freq.json"
    path.write_text(json.dumps({"house": 5.6}))
    assert frequency.sync_content(repo, 1, path) == 1
    assert frequency.sync_content(repo, 1, path) == 0


def test_broken_frequency_file_does_not_stop_the_bot(db, tmp_path):
    path = tmp_path / "freq.json"
    path.write_text("{not json")
    assert frequency.sync_content(VocabRepository(db), 1, path) == 0


def test_old_database_gets_the_frequency_column(tmp_path):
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

    columns = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(words)")}
    assert "frequency" in columns
