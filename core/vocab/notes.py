"""Usage notes for words that are easy to confuse with another word that has
the same or a similar translation (say/tell, borrow/lend, rob/steal).

Notes live in content/vocab_notes/*.json as `[{"word": "say", "note": "..."}]`
(written by hand, no API) and are copied into `words.usage_note` at startup.
Only words that really cause doubt get one. Shown as "💡 Різниця" after a
card is revealed and under a wrong answer in the translate / fill-blank modes.
Words added later by hand get a note from the AI in the same request as their
sentences, when the AI thinks one is needed.
"""

import json
import logging
from pathlib import Path

from core.vocab.repository import VocabRepository

logger = logging.getLogger(__name__)

CONTENT_DIR = Path(__file__).resolve().parents[2] / "content" / "vocab_notes"


class ContentError(ValueError):
    pass


def load_file(path: Path) -> dict[str, str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ContentError(f"{path.name}: expected a list")
    result = {}
    for item in data:
        if not isinstance(item, dict) or not str(item.get("word", "")).strip() or not str(item.get("note", "")).strip():
            raise ContentError(f"{path.name}: bad item {item!r}")
        key = " ".join(item["word"].lower().split())
        if key in result:
            raise ContentError(f"{path.name}: duplicate word {key!r}")
        result[key] = item["note"].strip()
    return result


def load_all(content_dir: Path = CONTENT_DIR) -> dict[str, str]:
    notes: dict[str, str] = {}
    for path in sorted(content_dir.glob("*.json")):
        notes.update(load_file(path))
    return notes


def sync_content(repo: VocabRepository, user_id: int, content_dir: Path = CONTENT_DIR) -> int:
    try:
        notes = load_all(content_dir)
    except (OSError, ValueError):
        logger.exception("Could not read usage notes from %s", content_dir)
        return 0
    changed = repo.set_usage_notes(user_id, notes) if notes else 0
    if changed:
        logger.info("Updated usage notes for %d words", changed)
    return changed
