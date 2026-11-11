"""How common each word of the base is, so packs start with useful words.

`content/word_frequency.json` maps a lowercased word/phrase of the base to
its Zipf frequency (log10 of occurrences per billion words: ~7 for "the",
~4 for "patience", ~2 for "bewilder"). It was computed once, offline, with
the `wordfreq` library (not a bot dependency); for a phrase the rarest
content word counts, minus 0.3. Synced into `words.frequency` at startup;
words missing from the file (added later by hand) stay NULL.
"""

import json
import logging
from pathlib import Path

from core.vocab.repository import VocabRepository

logger = logging.getLogger(__name__)

FREQUENCY_FILE = Path(__file__).resolve().parents[2] / "content" / "word_frequency.json"


def load(path: Path = FREQUENCY_FILE) -> dict[str, float]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return {" ".join(str(k).lower().split()): float(v) for k, v in data.items()}


def sync_content(repo: VocabRepository, user_id: int, path: Path = FREQUENCY_FILE) -> int:
    try:
        frequencies = load(path)
    except (OSError, ValueError):
        logger.exception("Could not read word frequencies from %s", path)
        return 0
    changed = repo.set_frequencies(user_id, frequencies)
    if changed:
        logger.info("Updated frequency for %d words", changed)
    return changed
