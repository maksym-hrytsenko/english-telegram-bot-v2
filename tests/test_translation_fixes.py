import re
from pathlib import Path

from core.vocab.repository import VocabRepository
from scripts import apply_translation_fixes as fixer

SHIPPED = Path(__file__).resolve().parents[1] / "content" / "translation_fixes"


def _tsv(tmp_path, rows):
    path = tmp_path / "fixes.tsv"
    path.write_text("english\told\tnew\treason\n" + "".join("\t".join(r) + "\n" for r in rows), encoding="utf-8")
    return path


def test_shipped_fix_lists_are_valid():
    for path in SHIPPED.glob("*.tsv"):
        fixes = fixer.load_fixes(path)
        assert fixes
        assert all(f.old != f.new for f in fixes)
        # a translation is the prompt in "uk -> en" modes: no English in it,
        # or it would give the answer away
        assert not [f.english for f in fixes if re.search(r"[A-Za-z]", f.new)]


def test_dry_run_changes_nothing(db, tmp_path):
    repo = VocabRepository(db)
    w = repo.add_word(1, "blind", "слепой")
    fixes = fixer.load_fixes(_tsv(tmp_path, [("blind", "слепой", "сліпий", "russian")]))

    report = fixer.apply_fixes(db.path, fixes, write=False)

    assert [f.english for f in report.applied] == ["blind"]
    assert repo.get_word(w.id).translation == "слепой"


def test_apply_updates_only_words_still_holding_the_old_translation(db, tmp_path):
    repo = VocabRepository(db)
    a = repo.add_word(1, "blind", "слепой")
    b = repo.add_word(1, "cage", "клітка (вже виправлено вручну)")
    c = repo.add_word(1, "bench", "лавка")
    fixes = fixer.load_fixes(
        _tsv(
            tmp_path,
            [
                ("blind", "слепой", "сліпий", "r"),
                ("cage", "клетка", "клітка", "r"),
                ("bench", "скамейка", "лавка", "r"),
                ("ghost-word", "x", "y", "r"),
            ],
        )
    )

    report = fixer.apply_fixes(db.path, fixes, write=True)

    assert repo.get_word(a.id).translation == "сліпий"
    assert repo.get_word(b.id).translation == "клітка (вже виправлено вручну)"
    assert [f.english for f, _ in report.changed] == ["cage"]
    assert [f.english for f in report.already] == ["bench"]
    assert [f.english for f in report.missing] == ["ghost-word"]
    assert repo.get_word(c.id).translation == "лавка"


def test_main_backs_up_before_writing(db, tmp_path, capsys):
    VocabRepository(db).add_word(1, "blind", "слепой")
    path = _tsv(tmp_path, [("blind", "слепой", "сліпий", "r")])

    fixer.main([str(path), "--db", db.path, "--apply"])

    backups = list(Path(db.path).parent.glob("*.bak-translation-fixes-*"))
    assert len(backups) == 1
    assert "Applied: 1 of 1" in capsys.readouterr().out
