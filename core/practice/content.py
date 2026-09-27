"""Prepared tasks of "🎯 Тренування": one JSON file per task type in
content/practice/ (<mode key>.json, format: content/practice/README.md).

`sync_content` loads them into the `practice_tasks` table at startup: a new
id is added, an edited task is updated in place (progress is kept). The same
`parse_payload` validates what the AI generates once a file is used up
(core/practice/pool.py), so a generated task that breaks the format is
dropped instead of shown.
"""

import json
import logging
import re
from pathlib import Path

from core.practice import tasks
from core.practice.models import SOURCE_FAKE
from core.practice.modes import (
    BLITZ,
    BUILD,
    COLLOCATION,
    CONTENT_MODE_KEYS,
    DEFINITION,
    DIALOGUE,
    DICTATION,
    FIND_ERROR,
)
from core.practice.repository import PracticeRepository

logger = logging.getLogger(__name__)

CONTENT_DIR = Path(__file__).resolve().parents[2] / "content" / "practice"
BLANK = "___"
MAX_BUTTON_WORDS = 14  # word buttons in build / find_error
OPTION_COUNTS = {FIND_ERROR: 3, DEFINITION: 4, COLLOCATION: 4, DIALOGUE: 3, BLITZ: 4}


class ContentError(ValueError):
    """A task is malformed (message names the file/source and the task)."""


def _require(condition: bool, where: str, message: str) -> None:
    if not condition:
        raise ContentError(f"{where}: {message}")


def _text(raw: dict, field: str, where: str) -> str:
    value = raw.get(field)
    _require(isinstance(value, str) and value.strip(), where, f'"{field}" must be a non-empty string')
    return " ".join(value.split())


def _optional_text(raw: dict, field: str, where: str) -> str | None:
    if raw.get(field) is None:
        return None
    return _text(raw, field, where)


def _string_list(raw: dict, field: str, where: str, required: bool = True) -> list[str]:
    value = raw.get(field)
    if value is None and not required:
        return []
    _require(
        isinstance(value, list) and value and all(isinstance(v, str) and v.strip() for v in value),
        where,
        f'"{field}" must be a non-empty list of non-empty strings',
    )
    return [" ".join(v.split()) for v in value]


def _options(raw: dict, mode: str, where: str) -> tuple[list[str], str]:
    options = _string_list(raw, "options", where)
    count = OPTION_COUNTS[mode]
    _require(len(options) == count, where, f'"options" must have exactly {count} items')
    _require(len({o.lower() for o in options}) == count, where, '"options" must be distinct')
    answer = _text(raw, "answer", where)
    _require(answer in options, where, '"answer" must be one of "options"')
    return options, answer


def _word_count(sentence: str, where: str, low: int = 3, high: int = MAX_BUTTON_WORDS) -> list[str]:
    found = tasks.words(sentence)
    _require(low <= len(found) <= high, where, f"a sentence must have {low}-{high} words, got {len(found)}")
    return found


def _parse_build(raw: dict, where: str) -> dict:
    en = _text(raw, "en", where)
    sentence_words = _word_count(en, where)
    extra = _string_list(raw, "extra", where)
    _require(1 <= len(extra) <= 3, where, '"extra" must have 1-3 words')
    _require(all(" " not in w for w in extra), where, 'every "extra" item must be one word')
    lowered = {w.lower() for w in sentence_words}
    _require(all(w.lower() not in lowered for w in extra), where, '"extra" words must not be in the sentence')
    _require(len(sentence_words) + len(extra) <= MAX_BUTTON_WORDS, where, f"at most {MAX_BUTTON_WORDS} buttons")
    alternatives = _string_list(raw, "alternatives", where, required=False)
    tiles = sorted(w.lower() for w in sentence_words + extra)
    for alt in alternatives:
        alt_words = [w.lower() for w in tasks.words(alt)]
        _require(len(alt_words) == len(sentence_words), where, f'alternative "{alt}" must have as many words as "en"')
        remaining = list(tiles)
        for w in alt_words:
            _require(w in remaining, where, f'alternative "{alt}" uses "{w}", which is not among the buttons')
            remaining.remove(w)
    payload = {"uk": _text(raw, "uk", where), "en": en, "extra": extra}
    if alternatives:
        payload["alternatives"] = alternatives
    return payload


def _parse_dictation(raw: dict, where: str) -> dict:
    en = _text(raw, "en", where)
    _word_count(en, where, high=16)
    _require(not re.search(r"\d", en), where, "no digits: the answer would depend on digits vs words")
    payload = {"en": en, "uk": _text(raw, "uk", where)}
    alternatives = _string_list(raw, "alternatives", where, required=False)
    if alternatives:
        payload["alternatives"] = alternatives
    return payload


def _parse_find_error(raw: dict, where: str) -> dict:
    sentence = _text(raw, "sentence", where)
    sentence_words = _word_count(sentence, where)
    error = _text(raw, "error", where)
    _require(sentence_words.count(error) == 1, where, f'"error" ("{error}") must be exactly one word of the sentence')
    options, answer = _options(raw, FIND_ERROR, where)
    _require(error not in options, where, '"options" must not contain the wrong word itself')
    return {
        "sentence": sentence,
        "error": error,
        "options": options,
        "answer": answer,
        "explanation": _text(raw, "explanation", where),
        "uk": _text(raw, "uk", where),
    }


def _parse_definition(raw: dict, where: str) -> dict:
    definition = _text(raw, "definition", where)
    options, answer = _options(raw, DEFINITION, where)
    _require(
        not re.search(rf"\b{re.escape(answer.lower())}\b", definition.lower()), where, "the definition gives the answer away"
    )
    payload = {"definition": definition, "options": options, "answer": answer, "uk": _text(raw, "uk", where)}
    example = _optional_text(raw, "example", where)
    if example:
        payload["example"] = example
    return payload


def _parse_collocation(raw: dict, where: str) -> dict:
    sentence = _text(raw, "sentence", where)
    _require(sentence.count(BLANK) == 1, where, f'"sentence" must contain exactly one {BLANK}')
    options, answer = _options(raw, COLLOCATION, where)
    return {
        "sentence": sentence,
        "options": options,
        "answer": answer,
        "phrase": _text(raw, "phrase", where),
        "uk": _text(raw, "uk", where),
    }


def _parse_dialogue(raw: dict, where: str) -> dict:
    lines = _string_list(raw, "lines", where)
    _require(2 <= len(lines) <= 6, where, '"lines" must have 2-6 lines')
    _require(
        lines[-1].count(BLANK) == 1 and all(BLANK not in line for line in lines[:-1]),
        where,
        f"only the last line has a {BLANK} (the reply to choose)",
    )
    options, answer = _options(raw, DIALOGUE, where)
    return {
        "situation": _text(raw, "situation", where),
        "lines": lines,
        "options": options,
        "answer": answer,
        "explanation": _text(raw, "explanation", where),
    }


def _parse_blitz(raw: dict, where: str) -> dict:
    options, answer = _options(raw, BLITZ, where)
    return {"q": _text(raw, "q", where), "options": options, "answer": answer}


_PARSERS = {
    BUILD: _parse_build,
    DICTATION: _parse_dictation,
    FIND_ERROR: _parse_find_error,
    DEFINITION: _parse_definition,
    COLLOCATION: _parse_collocation,
    DIALOGUE: _parse_dialogue,
    BLITZ: _parse_blitz,
}


def parse_payload(mode: str, raw, where: str) -> dict:
    """The task's normalized fields (without "id"); ContentError if malformed."""
    _require(isinstance(raw, dict), where, "a task must be an object")
    return _PARSERS[mode](raw, where)


def summary(mode: str, payload: dict) -> str:
    """One line that identifies a task - what the AI is told not to repeat."""
    field = {
        BUILD: "en",
        DICTATION: "en",
        FIND_ERROR: "sentence",
        DEFINITION: "answer",
        COLLOCATION: "phrase",
        BLITZ: "q",
    }.get(mode)
    return payload[field] if field else " / ".join(payload["lines"])


def load_file(path: Path) -> tuple[str, list[tuple[str, dict]]]:
    """(mode, [(id, payload), ...]) of one content file."""
    source = path.name
    mode = path.stem
    _require(mode in CONTENT_MODE_KEYS, source, f"file name must be one of {[k + '.json' for k in CONTENT_MODE_KEYS]}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ContentError(f"{source}: invalid JSON ({e})") from e
    _require(isinstance(data, dict) and isinstance(data.get("tasks"), list), source, 'top level needs a "tasks" list')
    _require(data.get("mode") == mode, source, f'"mode" must be "{mode}"')
    seen: set[str] = set()
    result = []
    for raw in data["tasks"]:
        key = raw.get("id") if isinstance(raw, dict) else None
        where = f"{source} [{key}]"
        _require(isinstance(key, str) and key.strip(), where, 'every task needs a non-empty "id"')
        _require(key not in seen, where, "duplicate id")
        seen.add(key)
        result.append((key, parse_payload(mode, raw, where)))
    return mode, result


def sync_content(repo: PracticeRepository, content_dir: Path = CONTENT_DIR) -> dict[str, int]:
    """Loads every content file (mode -> number of tasks in it). A broken
    file is logged and skipped, it never stops the bot
    (tests/test_practice_content.py validates every shipped file). Also drops
    FakeProvider placeholders left by a run without an API key."""
    repo.delete_by_source(SOURCE_FAKE)
    loaded: dict[str, int] = {}
    for path in sorted(content_dir.glob("*.json")):
        try:
            mode, items = load_file(path)
        except ContentError:
            logger.exception("Skipping broken practice file %s", path.name)
            continue
        repo.sync_prepared(mode, items)
        loaded[mode] = len(items)
    return loaded
