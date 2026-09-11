from migrate_old_data import migrate, parse_file
from core.vocab.repository import VocabRepository


def test_parse_file_arrow_format(tmp_path):
    p = tmp_path / "words.txt"
    p.write_text("abandon -> залишити, занедбати\nabate -> зменшуватися\n", encoding="utf-8")
    assert parse_file(p) == [("abandon", "залишити, занедбати"), ("abate", "зменшуватися")]


def test_parse_file_dash_format():
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "words.txt"
        p.write_text("response - відповідь  \nalmost - майже  \n", encoding="utf-8")
        assert parse_file(p) == [("response", "відповідь"), ("almost", "майже")]


def test_parse_file_arrow_format_tolerates_internal_hyphen(tmp_path):
    p = tmp_path / "w.txt"
    p.write_text("well-known -> добре відомий\n", encoding="utf-8")
    assert parse_file(p) == [("well-known", "добре відомий")]


def test_parse_file_skips_blank_and_malformed_lines(tmp_path):
    p = tmp_path / "w.txt"
    p.write_text("\nabandon -> залишити\nno separator here\n", encoding="utf-8")
    assert parse_file(p) == [("abandon", "залишити")]


def test_migrate_dedups_within_and_across_files_case_insensitively(db, tmp_path):
    (tmp_path / "a.txt").write_text("Hello -> привіт\nworld -> світ\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("hello -> хай\nworld -> світ\nnew -> новий\n", encoding="utf-8")
    repo = VocabRepository(db)
    stats = migrate(tmp_path, repo, user_id=1)
    assert stats["imported"] == 3
    assert stats["skipped_duplicate_in_file"] == 2
    assert repo.count_words(1) == 3


def test_migrate_skips_words_already_in_db(db, tmp_path):
    repo = VocabRepository(db)
    repo.add_word(1, "hello", "старий переклад")
    (tmp_path / "a.txt").write_text("hello -> привіт\n", encoding="utf-8")
    stats = migrate(tmp_path, repo, user_id=1)
    assert stats["imported"] == 0
    assert stats["skipped_existing_in_db"] == 1
