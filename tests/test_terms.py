import json
import sqlite3

import pytest

from core.common.storage.db import Database
from core.terms.content import ContentError, find_duplicates, load_terms, sync_content, validate
from core.terms.models import STATUS_NEW
from core.terms.repository import TermsRepository
from core.vocab.repository import VocabRepository


def _term(ru="функция", en="function"):
    return {"term_ru": ru, "term_en": en, "context": None, "source": "1 - Intro / 1. Lesson"}


def _write(tmp_path, terms):
    (tmp_path / "terms.json").write_text(json.dumps(terms, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def test_shipped_terms_are_valid_and_unique():
    terms = load_terms()
    assert terms
    assert find_duplicates(terms, "term_ru") == []
    assert find_duplicates(terms, "term_en") == []


def test_duplicates_ignore_case_spaces_and_yo():
    terms = [_term("Ёлка  код"), _term("елка код", "other")]
    assert find_duplicates(terms) == ["елка код"]
    with pytest.raises(ContentError):
        validate(terms)


def test_missing_translation_is_rejected():
    with pytest.raises(ContentError):
        validate([_term(en=" ")])


def test_sync_adds_terms_with_new_status(db, tmp_path):
    repo = TermsRepository(db)
    sync_content(repo, _write(tmp_path, [_term()]))
    stored = repo.get_all()
    assert [(t.term_ru, t.term_en, t.status) for t in stored] == [("функция", "function", STATUS_NEW)]


def test_resync_updates_content_and_keeps_status(db, tmp_path):
    repo = TermsRepository(db)
    sync_content(repo, _write(tmp_path, [_term()]))
    repo.set_status(repo.get_all()[0].id, "learned")

    sync_content(repo, _write(tmp_path, [_term(en="func")]))

    stored = repo.get_all()
    assert len(stored) == 1
    assert (stored[0].term_en, stored[0].status) == ("func", "learned")


def test_sync_does_not_touch_main_vocabulary(db, tmp_path):
    vocab = VocabRepository(db)
    vocab.add_word(1, "hello", "привіт")
    sync_content(TermsRepository(db), _write(tmp_path, [_term()]))
    with db.connect() as conn:
        rows = conn.execute("SELECT english FROM words").fetchall()
    assert [row["english"] for row in rows] == ["hello"]


def test_existing_database_gets_the_table_and_keeps_words(tmp_path):
    path = tmp_path / "old.db"
    database = Database(str(path))
    database.init_schema()
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE professional_terms")
    conn.execute("INSERT INTO users (id, telegram_id) VALUES (1, 1)")
    conn.execute("INSERT INTO words (user_id, english, translation) VALUES (1, 'old', 'старий')")
    conn.commit()
    conn.close()

    database.init_schema()

    with database.connect() as check:
        assert check.execute("SELECT COUNT(*) FROM professional_terms").fetchone()[0] == 0
        assert check.execute("SELECT COUNT(*) FROM words").fetchone()[0] == 1


def test_every_shipped_term_has_a_ukrainian_translation():
    terms = load_terms()
    assert all(isinstance(t["term_uk"], str) and t["term_uk"].strip() for t in terms)
    assert not any("ы" in t["term_uk"] or "ё" in t["term_uk"] or "э" in t["term_uk"] for t in terms)


def test_old_database_gets_term_uk_and_sync_fills_it(tmp_path):
    path = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, telegram_id INTEGER UNIQUE NOT NULL);"
        "INSERT INTO users (telegram_id) VALUES (42);"
        "CREATE TABLE professional_terms (id INTEGER PRIMARY KEY, term_ru TEXT NOT NULL UNIQUE, "
        "term_en TEXT NOT NULL, context TEXT, source TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new', "
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP);"
        "INSERT INTO professional_terms (term_ru, term_en, source, status) VALUES ('функция', 'function', 's', 'learned');"
    )
    conn.commit()
    conn.close()
    db = Database(path)
    db.init_schema()
    repo = TermsRepository(db)

    sync_content(repo, _write(tmp_path, [{**_term(), "term_uk": "функція"}]))

    term = repo.get_all()[0]
    assert term.term_uk == "функція" and term.native() == "функція"
    assert term.status == "learned"  # progress kept


def test_study_set_takes_unlearned_terms_in_course_order(db, tmp_path):
    repo = TermsRepository(db)
    sync_content(repo, _write(tmp_path, [_term("а", "a"), _term("б", "b"), _term("в", "c")]))
    first = repo.get_all()[0]
    repo.set_status(first.id, "learned")

    assert [t.term_en for t in repo.study_set(10)] == ["b", "c"]
    assert repo.counts() == (1, 3)
