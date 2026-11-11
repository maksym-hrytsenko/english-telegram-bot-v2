import json

from core.common.storage.db import Database
from core.vocab import translations
from core.vocab.repository import VocabRepository


def _write(tmp_path, name, data):
    folder = tmp_path / "ru"
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def test_russian_user_gets_russian_translations_and_ukrainian_user_does_not(db, tmp_path):
    repo = VocabRepository(db)
    w = repo.add_word(1, "House", "будинок")
    s = repo.add_sentence(w.id, "My ___ is big.", "house", "Мій будинок великий.", "prepared")
    _write(tmp_path, "words.json", {"house": "дом"})
    _write(tmp_path, "sentences.json", {"My ___ is big.": "Мой дом большой."})

    translations.sync_content(repo, 1, tmp_path)

    assert repo.get_word(w.id).translation == "будинок"
    ru = VocabRepository(db, lang="ru")
    assert ru.get_word(w.id).translation == "дом"
    assert ru.get_sentence(s.id).translation == "Мой дом большой."
    assert ru.get_words_by_ids([w.id])[0].translation == "дом"
    assert [x.id for x in ru.get_words_by_translation(1, "дом")] == [w.id]  # translate mode looks up in ru


def test_missing_russian_translation_falls_back_to_ukrainian_and_is_logged(db, caplog):
    w = VocabRepository(db).add_word(1, "cat", "кіт")
    ru = VocabRepository(db, lang="ru")
    with caplog.at_level("WARNING"):
        assert ru.get_word(w.id).translation == "кіт"
    assert any("No ru translation for word 'cat'" in r.message for r in caplog.records)


def test_usage_note_translation_and_fallback(db, tmp_path):
    repo = VocabRepository(db)
    a = repo.add_word(1, "borrow", "позичати")
    b = repo.add_word(1, "lend", "позичати комусь")
    repo.set_usage_note(a.id, "borrow — брати")
    repo.set_usage_note(b.id, "lend — давати")
    _write(tmp_path, "notes.json", {"borrow": "borrow — брать"})
    translations.sync_content(repo, 1, tmp_path)

    ru = VocabRepository(db, lang="ru")
    assert ru.get_word(a.id).usage_note == "borrow — брать"
    assert ru.get_word(b.id).usage_note == "lend — давати"  # not translated yet: Ukrainian, not empty


def test_sync_is_idempotent(db, tmp_path):
    repo = VocabRepository(db)
    repo.add_word(1, "house", "будинок")
    _write(tmp_path, "words.json", {"house": "дом"})
    assert translations.sync_content(repo, 1, tmp_path)["ru/words"] == 1
    assert translations.sync_content(repo, 1, tmp_path)["ru/words"] == 0


def test_changing_language_keeps_progress(db, tmp_path):
    repo = VocabRepository(db)
    w = repo.add_word(1, "house", "будинок")
    repo.set_learned(w.id, True)
    _write(tmp_path, "words.json", {"house": "дом"})
    translations.sync_content(repo, 1, tmp_path)

    repo.lang = "ru"
    assert repo.get_word(w.id).is_learned and repo.count_learned(1) == 1


def test_old_database_gets_the_translation_tables(tmp_path):
    import sqlite3

    path = str(tmp_path / "legacy.db")
    sqlite3.connect(path).close()
    Database(path).init_schema()
    tables = {r[0] for r in sqlite3.connect(path).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"word_translations", "sentence_translations"} <= tables


# --- practice ----------------------------------------------------------------


def test_russian_user_gets_russian_practice_fields(db, tmp_path):
    from core.practice import translations as practice_translations
    from core.practice.repository import PracticeRepository

    repo = PracticeRepository(db)
    repo.sync_prepared("build", [("b001", {"uk": "Я живу тут.", "en": "I live here.", "extra": []})])
    repo.sync_prepared("blitz", [("z001", {"q": "🇺🇦 впевнений", "options": ["confident", "x"], "answer": "confident"})])
    folder = tmp_path / "ru" / "practice"
    folder.mkdir(parents=True)
    (folder / "build.json").write_text(json.dumps({"b001": {"uk": "Я живу здесь."}}, ensure_ascii=False), encoding="utf-8")

    assert practice_translations.sync_content(repo, tmp_path) == 1
    assert practice_translations.sync_content(repo, tmp_path) == 0

    uk_task = repo.unseen_tasks(1, "build", 5)[0]
    assert uk_task.payload["uk"] == "Я живу тут."
    repo.lang = "ru"
    assert repo.get_task(uk_task.id).payload == {"uk": "Я живу здесь.", "en": "I live here.", "extra": []}
    blitz = repo.unseen_tasks(1, "blitz", 5)[0]
    assert blitz.payload["q"] == "🇺🇦 впевнений"  # not translated yet: Ukrainian, never empty


def test_generated_practice_tasks_keep_their_translations(db):
    from core.practice.repository import PracticeRepository

    repo = PracticeRepository(db, lang="ru")
    task = repo.add_generated(
        "dictation", [{"en": "Hi.", "uk": "Привіт."}], "ai", translations=[{"ru": {"uk": "Привет."}}]
    )[0]
    assert task.payload["uk"] == "Привет."
    assert repo.get_task(task.id).payload["uk"] == "Привет."
    repo.lang = "uk"
    assert repo.get_task(task.id).payload["uk"] == "Привіт."
