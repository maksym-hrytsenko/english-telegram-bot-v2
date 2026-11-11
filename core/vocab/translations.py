"""Word-base content in languages other than Ukrainian (SPEC.md 5.1).

content/translations/<lang>/
    words.json      {"english": "translation"}
    notes.json      {"english": "usage note"}         (for words that have one)
    sentences.json  {"English sentence with ___": "translation"}

Synced into word_translations / sentence_translations at startup, writing
only what changed. Keys match the base case-insensitively (words) or exactly
(sentences). Anything missing is shown in Ukrainian and logged (core/common/i18n).
"""

import json
import logging
from pathlib import Path

from core.common.i18n import DEFAULT_LANGUAGE, LANGUAGES
from core.vocab.repository import VocabRepository

logger = logging.getLogger(__name__)

CONTENT_DIR = Path(__file__).resolve().parents[2] / "content" / "translations"


def _load(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected an object")
    return {k: v.strip() for k, v in data.items() if isinstance(v, str) and v.strip()}


def _by_word(values: dict[str, str]) -> dict[str, str]:
    return {" ".join(k.lower().split()): v for k, v in values.items()}


def sync_content(repo: VocabRepository, user_id: int, content_dir: Path = CONTENT_DIR) -> dict[str, int]:
    changed = {}
    for lang in LANGUAGES:
        if lang == DEFAULT_LANGUAGE:
            continue
        folder = content_dir / lang
        try:
            changed[f"{lang}/words"] = repo.sync_word_translations(
                user_id, lang, "translation", _by_word(_load(folder / "words.json"))
            )
            changed[f"{lang}/notes"] = repo.sync_word_translations(
                user_id, lang, "usage_note", _by_word(_load(folder / "notes.json"))
            )
            changed[f"{lang}/sentences"] = repo.sync_sentence_translations(
                user_id, lang, _load(folder / "sentences.json")
            )
        except (OSError, ValueError):
            logger.exception("Could not load %s translations of the word base", lang)
    if any(changed.values()):
        logger.info("Updated word-base translations: %s", {k: v for k, v in changed.items() if v})
    return changed
