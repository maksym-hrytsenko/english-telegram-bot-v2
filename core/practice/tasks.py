"""Pure per-type task logic of "🎯 Тренування": splitting sentences into
buttons, checking answers. No Telegram, DB or AI - the handler renders what
this returns, content.py validates files against the same rules.

Checking is local and deterministic, like the curated grammar exercises:
buttons are compared exactly, typed dictation is folded to one canonical
form (case, punctuation, apostrophes, contractions) and then compared
exactly - a typo is a mistake, "✏️ Це автокорекція" covers the phone's
autocorrect.
"""

from core.common.i18n import t
import difflib
import random
import re

from core.grammar.exercises import canonical_answer

# Stripped from both ends of a word when a sentence becomes buttons/words;
# apostrophes stay ("don't", "I'm").
_EDGE_PUNCTUATION = ".,!?;:\"“”«»()—–"
# Hyphens too, so "great-grandfather" == "great grandfather".
_INNER_PUNCTUATION = re.compile(r"[.,!?;:\"“”«»()—–-]+")


def words(sentence: str) -> list[str]:
    result = []
    for raw in sentence.split():
        word = raw.strip(_EDGE_PUNCTUATION)
        if word:
            result.append(word)
    return result


def _folded(items: list[str]) -> list[str]:
    return [w.replace("’", "'").lower() for w in items]


# --- 🧱 Збери речення ------------------------------------------------------


def _keeps_capital(word: str) -> bool:
    return word == "I" or word.startswith("I'") or word.startswith("I’")


def build_tiles(payload: dict) -> list[str]:
    """The sentence's words plus the extra ones, shuffled. The first word
    loses its capital letter (unless it is "I"), or it would give away where
    the sentence starts."""
    sentence_words = words(payload["en"])
    first = sentence_words[0]
    if not _keeps_capital(first):
        sentence_words[0] = first[:1].lower() + first[1:]
    tiles = sentence_words + list(payload.get("extra", []))
    random.shuffle(tiles)
    return tiles


def build_length(payload: dict) -> int:
    return len(words(payload["en"]))


def check_build(chosen: list[str], payload: dict) -> bool:
    accepted = [payload["en"], *payload.get("alternatives", [])]
    return any(_folded(chosen) == _folded(words(sentence)) for sentence in accepted)


def assembled_text(chosen: list[str]) -> str:
    if not chosen:
        return "…"
    text = " ".join(chosen)
    return text[:1].upper() + text[1:]


# --- 🎧 Диктант ------------------------------------------------------------


def _dictation_form(text: str) -> str:
    return canonical_answer(_INNER_PUNCTUATION.sub(" ", text))


def check_dictation(given: str, payload: dict) -> bool:
    form = _dictation_form(given)
    return bool(form) and any(form == _dictation_form(s) for s in [payload["en"], *payload.get("alternatives", [])])


def dictation_misses(given: str, payload: dict) -> list[str]:
    """Words of the sentence the answer got wrong or left out, for the
    feedback ("не так: ..."). Compares the canonical forms word by word."""
    expected = _dictation_form(payload["en"]).split()
    got = _dictation_form(given).split()
    misses = []
    for tag, i1, i2, _, _ in difflib.SequenceMatcher(None, expected, got).get_opcodes():
        if tag in ("replace", "delete"):
            misses.extend(expected[i1:i2])
    return misses


# --- 🔍 Знайди помилку -----------------------------------------------------


def error_words(payload: dict) -> list[str]:
    return words(payload["sentence"])


def error_index(payload: dict) -> int:
    return error_words(payload).index(payload["error"])


# An option that means "the word is extra, remove it".
REMOVE_WORD = "—"


def corrected_sentence(payload: dict) -> str:
    pattern = rf"(?<![\w'’]){re.escape(payload['error'])}(?![\w'’])"
    if payload["answer"] == REMOVE_WORD:
        fixed = re.sub(pattern + r"\s*", "", payload["sentence"], count=1)
        return fixed[:1].upper() + fixed[1:]
    return re.sub(pattern, lambda _: payload["answer"], payload["sentence"], count=1)


def option_label(option: str) -> str:
    return t('🗑 прибрати слово') if option == REMOVE_WORD else option


# --- tasks answered with one of the option buttons -------------------------


def shuffled_options(payload: dict) -> list[str]:
    options = list(payload["options"])
    random.shuffle(options)
    return options
