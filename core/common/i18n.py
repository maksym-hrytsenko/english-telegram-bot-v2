"""Languages the user can learn English from, and translation of the bot's
own texts (SPEC.md 5.1).

Ukrainian is the source language: every text in the code is written in
Ukrainian and passed through `tr(text, lang)`. For another language the
text is looked up in `locales/<lang>.json` (`{"ukrainian source": "translation"}`).
Placeholders use str.format syntax and are filled after translation:
`tr("Помилок: {n}", lang).format(n=3)`. A text missing from the catalog is
shown in Ukrainian (never empty) and logged once.

Content (word translations, sentences, grammar, practice) is not here - it
is stored per language in the database / content files, see SPEC.md 5.1.
Adding a language = a code in LANGUAGES + locales/<code>.json + content.
"""

import json
import logging
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_LANGUAGE = "uk"
# code -> name of the language in that language (shown in the language picker)
LANGUAGES: dict[str, str] = {"uk": "Українська", "ru": "Русский"}
# code -> the name used inside AI prompts ("пиши ... мовою")
PROMPT_NAMES: dict[str, str] = {"uk": "українською", "ru": "російською"}

LOCALES_DIR = Path(__file__).resolve().parents[2] / "locales"

_missing_logged: set[tuple[str, str]] = set()


def _bound_user_language() -> str:
    from core.common import current_user

    user = current_user.get()
    return user.language if user is not None else DEFAULT_LANGUAGE


# The language of whoever the current work is for (core/common/current_user:
# the user of the Telegram update being handled). BotContext installs a
# provider that also covers "no update" (the owner's language).
_current_language = _bound_user_language


def set_current_language_provider(provider) -> None:
    global _current_language
    _current_language = provider


def current_language() -> str:
    return normalize(_current_language())


def t(text: str, /, **values) -> str:
    """`text` (Ukrainian source, may contain {placeholders}) in the current
    user's language, with `values` filled in."""
    translated = tr(text, current_language())
    return translated.format(**values) if values else translated


def normalize(lang: str | None) -> str:
    return lang if lang in LANGUAGES else DEFAULT_LANGUAGE


@lru_cache(maxsize=None)
def catalog(lang: str) -> dict[str, str]:
    if lang == DEFAULT_LANGUAGE:
        return {}
    path = LOCALES_DIR / f"{lang}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.exception("Could not read the %s catalog", lang)
        return {}


def tr(text: str, lang: str | None) -> str:
    lang = normalize(lang)
    if lang == DEFAULT_LANGUAGE or not text:
        return text
    translated = catalog(lang).get(text)
    if translated:
        return translated
    log_missing(lang, "ui", text)
    return text


def log_missing(lang: str, kind: str, key: str) -> None:
    """A text that has no translation into `lang` and is shown in Ukrainian
    instead - logged once per process."""
    marker = (lang, f"{kind}:{key}")
    if marker in _missing_logged:
        return
    _missing_logged.add(marker)
    logger.warning("No %s translation for %s %r - showing Ukrainian", lang, kind, key[:80])


def pick(values: dict[str, str | None], lang: str | None, kind: str, key: str) -> str | None:
    """`values` maps language code -> text (Ukrainian under "uk"). Returns the
    text in `lang`, falling back to Ukrainian (logged) when it's missing."""
    lang = normalize(lang)
    text = values.get(lang)
    if text:
        return text
    if lang != DEFAULT_LANGUAGE and values.get(DEFAULT_LANGUAGE):
        log_missing(lang, kind, key)
    return values.get(DEFAULT_LANGUAGE)
