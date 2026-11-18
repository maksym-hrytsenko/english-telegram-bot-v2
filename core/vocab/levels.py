"""CEFR levels of the word base and the levels each user wants new words from.

`content/word_levels.json` maps a lowercased word/phrase of the base to its
level, A1 (first words) .. C2 (rare, literary). It was made by hand: a first
guess from the word's frequency (content/word_frequency.json), then every
word reviewed and corrected (phrasal verbs, idioms and everyday words that
are rare in texts - "kangaroo", "get back at" - are where frequency lies).
Synced into `words.level` at startup; words missing from the file (added
later by hand) stay NULL.

A user picks the levels in "⚙️ Налаштування" (`users.word_levels`, e.g.
"A2,B1"; NULL = every level). New packs then take base words of those levels
only; words the user added by hand and words without a level always count.
"""

import json
import logging
from pathlib import Path

from core.vocab.repository import VocabRepository

logger = logging.getLogger(__name__)

LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")

# Shown next to the level code (translated at display time).
LEVEL_NAMES = {
    "A1": "Початковий",
    "A2": "Елементарний",
    "B1": "Середній",
    "B2": "Вище середнього",
    "C1": "Просунутий",
    "C2": "Вільне володіння",
}

LEVELS_FILE = Path(__file__).resolve().parents[2] / "content" / "word_levels.json"


def load(path: Path = LEVELS_FILE) -> dict[str, str]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return {" ".join(str(k).lower().split()): str(v).upper() for k, v in data.items() if str(v).upper() in LEVELS}


def sync_content(repo: VocabRepository, path: Path = LEVELS_FILE) -> int:
    try:
        levels = load(path)
    except (OSError, ValueError):
        logger.exception("Could not read word levels from %s", path)
        return 0
    changed = repo.set_levels(levels)
    if changed:
        logger.info("Updated level for %d words", changed)
    return changed


def parse(value: str | None) -> tuple[str, ...]:
    """The stored selection -> levels in order; nothing stored = every level."""
    chosen = {part.strip().upper() for part in (value or "").split(",")}
    levels = tuple(level for level in LEVELS if level in chosen)
    return levels or LEVELS


def serialize(levels) -> str | None:
    """Levels -> what is stored; every level (or none) is stored as NULL."""
    chosen = tuple(level for level in LEVELS if level in set(levels))
    if not chosen or chosen == LEVELS:
        return None
    return ",".join(chosen)


def toggle(current: tuple[str, ...], level: str) -> tuple[str, ...]:
    """`current` with `level` switched on/off; the last level can't be
    switched off (an empty choice would leave nothing to learn)."""
    if level not in LEVELS:
        return current
    if level in current:
        rest = tuple(lv for lv in current if lv != level)
        return rest or current
    return tuple(lv for lv in LEVELS if lv in current or lv == level)
