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
    with db.connect() as conn:
        conn.execute("UPDATE professional_terms SET status = 'learned'")
        conn.commit()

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
