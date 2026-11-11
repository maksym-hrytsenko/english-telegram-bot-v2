"""Grammar units in languages other than Ukrainian (SPEC.md 5.1).

content/translations/<lang>/grammar/unit_NNN.json:
    {"unit": 1,
     "theory": [{"title": "...", "body": "..."}, ...],          # same order as the unit's theory
     "exercises": {"1.1": {"prompt": "...", "explanation": "...",
                           "items": [...], "options": [...]}}}  # matching only: items/options

They replace the unit's *_uk fields for a user learning from `lang`.
Synced at startup after the units themselves (a unit re-loaded with a new
content version gets its translations back in the same run).
"""

import json
import logging
from pathlib import Path

from core.common.i18n import DEFAULT_LANGUAGE, LANGUAGES
from core.grammar.repository import GrammarRepository

logger = logging.getLogger(__name__)

CONTENT_DIR = Path(__file__).resolve().parents[2] / "content" / "translations"


def sync_content(repo: GrammarRepository, content_dir: Path = CONTENT_DIR) -> int:
    changed = 0
    for lang in LANGUAGES:
        if lang == DEFAULT_LANGUAGE:
            continue
        for path in sorted((content_dir / lang / "grammar").glob("unit_*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                changed += repo.sync_translations(
                    int(data["unit"]), lang, data.get("theory") or [], data.get("exercises") or {}
                )
            except (OSError, ValueError, KeyError, TypeError):
                logger.exception("Skipping broken grammar translation %s", path)
    if changed:
        logger.info("Updated %d grammar translation rows", changed)
    return changed
