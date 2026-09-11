"""One-time import of the old word lists into the SQLite `words` table.

Reads every *.txt file in OLD_WORDS_DIR (see .env). Each file is expected to
hold one "english -> translation" or "english - translation" pair per line
(this project's actual export files use both spellings) - the separator is
detected once per file from whether "->" appears anywhere in it, then applied
to every line, so English words/phrases containing a plain hyphen are not
mis-split. Duplicates (case-insensitive) within/between files and words
already present in the database are skipped, not treated as errors. All
imported words start with status='new' - there is no review history to
carry over.
"""

import re
from pathlib import Path

import config
from core.common.storage.db import Database
from core.common.storage.users import get_or_create_singleton_user
from core.vocab.repository import VocabRepository

DASH_SEPARATOR_PATTERN = re.compile(r"\s+-\s+")


def parse_file(path: Path) -> list[tuple[str, str]]:
    text = path.read_text(encoding="utf-8")
    use_arrow = "->" in text
    pairs: list[tuple[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("->", 1) if use_arrow else DASH_SEPARATOR_PATTERN.split(line, maxsplit=1)
        if len(parts) != 2:
            continue
        english, translation = parts[0].strip(), parts[1].strip()
        if english and translation:
            pairs.append((english, translation))
    return pairs


def collect_pairs(directory: Path) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for path in sorted(directory.glob("*.txt")):
        pairs.extend(parse_file(path))
    return pairs


def migrate(directory: Path, repo: VocabRepository, user_id: int) -> dict[str, int]:
    stats = {"imported": 0, "skipped_duplicate_in_file": 0, "skipped_existing_in_db": 0}
    seen: set[str] = set()
    for english, translation in collect_pairs(directory):
        key = english.lower()
        if key in seen:
            stats["skipped_duplicate_in_file"] += 1
            continue
        seen.add(key)
        if repo.word_exists(user_id, english):
            stats["skipped_existing_in_db"] += 1
            continue
        repo.add_word(user_id, english, translation)
        stats["imported"] += 1
    return stats


def main() -> None:
    directory = Path(config.OLD_WORDS_DIR)
    if not directory.is_dir():
        print(f"Директорія {directory} не знайдена. Нічого імпортувати.")
        return

    db = Database(config.DB_PATH)
    db.init_schema()
    user = get_or_create_singleton_user(db, config.ALLOWED_TELEGRAM_USER_ID)
    repo = VocabRepository(db)

    stats = migrate(directory, repo, user.id)
    print(f"Імпортовано: {stats['imported']}")
    print(f"Пропущено (дублікат у файлі): {stats['skipped_duplicate_in_file']}")
    print(f"Пропущено (вже є в базі): {stats['skipped_existing_in_db']}")


if __name__ == "__main__":
    main()
