"""Apply a reviewed list of translation fixes to a word database.

    python -m scripts.apply_translation_fixes content/translation_fixes/2026-11-11.tsv          # dry run
    python -m scripts.apply_translation_fixes content/translation_fixes/2026-11-11.tsv --apply  # write

The file is TSV with a header: english, old, new, reason. A row is applied
only when the word's current translation is still exactly `old` - a word the
user (or an earlier fix) has changed since is left alone and reported.
Before writing, a copy of the database is made next to it:
data/lexi.db.bak-translation-fixes-<date> (CLAUDE.md: back up before a mass
change of the real database). Nothing here calls any API.

On the server (after the user approves the list):
    sudo -u bot /home/bot/english-telegram-bot-v2/.venv/bin/python -m scripts.apply_translation_fixes \\
        content/translation_fixes/2026-11-11.tsv --db data/lexi.db --apply
"""

import argparse
import csv
import shutil
import sqlite3
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import config


@dataclass
class Fix:
    english: str
    old: str
    new: str
    reason: str


@dataclass
class Report:
    applied: list[Fix]
    already: list[Fix]  # current translation is already `new`
    changed: list[tuple[Fix, str]]  # current translation differs from `old` - skipped
    missing: list[Fix]  # no such word


def load_fixes(path: Path) -> list[Fix]:
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        fixes = [Fix(r["english"], r["old"], r["new"], r.get("reason") or "") for r in reader]
    seen = set()
    for fix in fixes:
        if not fix.english or not fix.new:
            raise ValueError(f"empty field in {fix}")
        if fix.english in seen:
            raise ValueError(f"duplicate word {fix.english!r}")
        seen.add(fix.english)
    return fixes


def apply_fixes(db_path: str, fixes: list[Fix], write: bool) -> Report:
    report = Report([], [], [], [])
    conn = sqlite3.connect(db_path)
    try:
        for fix in fixes:
            rows = conn.execute("SELECT id, translation FROM words WHERE english = ?", (fix.english,)).fetchall()
            if not rows:
                report.missing.append(fix)
                continue
            for word_id, current in rows:
                if current == fix.new:
                    report.already.append(fix)
                elif current != fix.old:
                    report.changed.append((fix, current))
                else:
                    report.applied.append(fix)
                    if write:
                        conn.execute("UPDATE words SET translation = ? WHERE id = ?", (fix.new, word_id))
        if write:
            conn.commit()
    finally:
        conn.close()
    return report


def backup(db_path: str) -> Path:
    target = Path(f"{db_path}.bak-translation-fixes-{date.today().isoformat()}")
    source = sqlite3.connect(db_path)
    dest = sqlite3.connect(target)
    try:
        source.backup(dest)  # consistent copy even if the bot is running
    finally:
        dest.close()
        source.close()
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("fixes", type=Path)
    parser.add_argument("--db", default=config.DB_PATH)
    parser.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    args = parser.parse_args(argv)

    fixes = load_fixes(args.fixes)
    if args.apply:
        print(f"Backup: {backup(args.db)}")
    report = apply_fixes(args.db, fixes, write=args.apply)
    verb = "Applied" if args.apply else "Would apply"
    print(f"{verb}: {len(report.applied)} of {len(fixes)}")
    print(f"Already fixed: {len(report.already)}")
    for fix, current in report.changed:
        print(f"SKIPPED (changed since): {fix.english}: now {current!r}, expected {fix.old!r}")
    for fix in report.missing:
        print(f"SKIPPED (no such word): {fix.english}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
