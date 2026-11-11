"""Professional terms extracted from video transcripts, kept apart from the
main `words` vocabulary. `sync_content` loads content/professional_terms/*.json
into the `professional_terms` table at startup; "💼 Терміни" studies them
(interfaces/telegram/handlers/terms.py). `term_uk` is the Ukrainian
translation shown to the user (the source course was in Russian).
"""

import json
from collections import Counter
from pathlib import Path

from core.terms.repository import TermsRepository

CONTENT_DIR = Path(__file__).resolve().parents[2] / "content" / "professional_terms"
REQUIRED_FIELDS = ("term_ru", "term_en", "source")


class ContentError(ValueError):
    """The term list is malformed or contains duplicates."""


def _normalize(text: str) -> str:
    return " ".join(text.casefold().replace("ё", "е").split())


def find_duplicates(terms: list[dict], field: str = "term_ru") -> list[str]:
    counts = Counter(_normalize(term[field]) for term in terms)
    return sorted(key for key, count in counts.items() if count > 1)


def validate(terms: list[dict]) -> None:
    for term in terms:
        for field in REQUIRED_FIELDS:
            value = term.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ContentError(f'{term}: "{field}" must be a non-empty string')
    duplicates = find_duplicates(terms)
    if duplicates:
        raise ContentError(f"duplicate terms: {duplicates}")


def load_terms(content_dir: Path = CONTENT_DIR) -> list[dict]:
    terms: list[dict] = []
    for path in sorted(content_dir.glob("*.json")):
        terms.extend(json.loads(path.read_text(encoding="utf-8")))
    validate(terms)
    return [{"context": None, "term_uk": None, **term} for term in terms]


def sync_content(repo: TermsRepository, content_dir: Path = CONTENT_DIR) -> None:
    repo.upsert_terms(load_terms(content_dir))
