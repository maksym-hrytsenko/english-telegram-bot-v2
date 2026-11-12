"""Translate the content by hand, portion by portion - no API, no services
(the way the Russian content was made, SPEC.md 5.1).

    python -m scripts.translate_manual status                # what is left, per part
    python -m scripts.translate_manual show <part> [--size N] # the next untranslated portion (JSON)
    python -m scripts.translate_manual apply <part> <file> [--size N]

`show` prints the next portion of not-yet-translated items of a part (words,
notes, sentences, grammar, practice) - the same portions as
scripts/translate_content.py builds. The translation is written as a JSON
file with the same keys (for sentences: {"s0": "...", ...}; for grammar: the
same nested structure) and passed to `apply`, which validates it (same keys,
blanks ___ and Markdown markers kept) and writes it into
content/translations/<lang>/. Items already translated are skipped, so the
work can be resumed at any time.
"""

import argparse
import json
import sys
from pathlib import Path

from scripts import translate_content as tc

PARTS = ("words", "notes", "sentences", "grammar", "practice")
LANG = "ru"


def _units(part: str, size: int | None):
    if size:
        tc.CHUNK[part] = size
    units = tc.build_units(LANG, {part}, tc.ROOT / "data" / "lexi.db")
    if part == "grammar":
        units = [u for u in units if not _grammar_piece_done(u)]
    return units


def _grammar_piece_done(unit) -> bool:
    """A piece of a multi-piece grammar unit already applied in full (pieces
    wait in the unit's .partial file until every piece has arrived)."""
    partial = tc._load_json(tc._out_dir(LANG) / "grammar" / f".{unit.meta['file']}.partial")
    return partial.get("pieces", {}).get(unit.custom_id, {}).keys() == unit.items.keys()


def status() -> dict[str, int]:
    result = {}
    for part in PARTS:
        units = tc.build_units(LANG, {part}, tc.ROOT / "data" / "lexi.db")
        result[part] = sum(len(u.items) for u in units)
    return result


def show(part: str, size: int | None) -> str:
    units = _units(part, size)
    if not units:
        return "{}"
    unit = units[0]
    return json.dumps({"unit": unit.custom_id, "items": unit.items}, ensure_ascii=False, separators=(",", ":"))


def apply(part: str, path: Path, size: int | None) -> tuple[int, list[str]]:
    units = _units(part, size)
    if not units:
        return 0, ["nothing left to translate"]
    translated = json.loads(path.read_text(encoding="utf-8"))
    unit = units[0]
    if part == "grammar" and translated.keys() != unit.items.keys():
        return 0, [f"keys differ from {unit.custom_id}"]
    return tc.apply_result(unit, translated, LANG)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("status", "show", "apply"))
    parser.add_argument("part", nargs="?", choices=PARTS)
    parser.add_argument("file", nargs="?")
    parser.add_argument("--size", type=int)
    args = parser.parse_args(argv)
    if args.command == "status":
        print(json.dumps(status(), indent=1))
    elif args.command == "show":
        print(show(args.part, args.size))
    else:
        written, problems = apply(args.part, Path(args.file), args.size)
        print(f"written: {written}")
        for problem in problems:
            print("problem:", problem)
        return 1 if problems else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
