"""Practice tasks in languages other than Ukrainian (SPEC.md 5.1).

content/translations/<lang>/practice/<mode>.json:
    {"b001": {"uk": "Я живу здесь уже пять лет."},
     "g001": {"situation": "В кафе", "explanation": "..."},
     "z001": {"q": "🌐 уверенный"}}

Keys are the task ids of content/practice/<mode>.json; the fields are the
task's Ukrainian ones (practice.repository.TRANSLATABLE_FIELDS) in `lang`.
"""

import json
import logging
from pathlib import Path

from core.common.i18n import DEFAULT_LANGUAGE, LANGUAGES
from core.practice.repository import PracticeRepository

logger = logging.getLogger(__name__)

CONTENT_DIR = Path(__file__).resolve().parents[2] / "content" / "translations"


def sync_content(repo: PracticeRepository, content_dir: Path = CONTENT_DIR) -> int:
    changed = 0
    for lang in LANGUAGES:
        if lang == DEFAULT_LANGUAGE:
            continue
        for path in sorted((content_dir / lang / "practice").glob("*.json")):
            try:
                values = json.loads(path.read_text(encoding="utf-8"))
                changed += repo.sync_translations(path.stem, lang, values)
            except (OSError, ValueError, TypeError):
                logger.exception("Skipping broken practice translation %s", path)
    if changed:
        logger.info("Updated %d practice task translations", changed)
    return changed
