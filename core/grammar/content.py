"""Curated grammar content: one JSON file per unit in content/grammar/.

    content/grammar/unit_001.json -> topic with order_index 1 (unit 1 of the
                                     curriculum in topics.py)

The JSON files are the source of truth (readable, diffable, editable by hand).
`sync_content` loads them into SQLite at startup; a unit is re-loaded only when
its "version" number in the file differs from the one stored in the database,
so bumping "version" after editing a file is what publishes the edit. Text is
English by default; the optional *_uk fields hold the Ukrainian translation
shown only when the user asks for it.
See content/grammar/README.md for the file format.
"""

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from core.grammar.models import (
    EXERCISE_ERROR_CORRECTION,
    EXERCISE_FILL_BLANK,
    EXERCISE_MATCHING,
    EXERCISE_MULTIPLE_CHOICE,
    EXERCISE_TRANSFORM,
    GrammarExercise,
    TheoryBlock,
)
from core.grammar.repository import GrammarRepository

logger = logging.getLogger(__name__)

CONTENT_DIR = Path(__file__).resolve().parents[2] / "content" / "grammar"
_UNIT_FILE_RE = re.compile(r"^unit_(\d+)\.json$")

TEXT_EXERCISE_TYPES = {EXERCISE_FILL_BLANK, EXERCISE_ERROR_CORRECTION, EXERCISE_TRANSFORM}

# Theory (English and Ukrainian) is sent with Telegram's legacy Markdown, where these characters open
# entities and an unbalanced one makes the whole message fail to send.
_FORBIDDEN_IN_THEORY = ("_", "`", "[")


class ContentError(ValueError):
    """A content file is malformed (message names the file and the item)."""


@dataclass
class UnitContent:
    unit: int
    title: str
    version: int
    theory: list[TheoryBlock]
    exercises: list[GrammarExercise]


def _require(condition: bool, where: str, message: str) -> None:
    if not condition:
        raise ContentError(f"{where}: {message}")


def _string_list(value, where: str, field: str) -> list[str]:
    _require(
        isinstance(value, list) and value and all(isinstance(v, str) and v.strip() for v in value),
        where,
        f'"{field}" must be a non-empty list of non-empty strings',
    )
    return value


def _check_markdown_safe(body: str, where: str, field: str) -> None:
    for char in _FORBIDDEN_IN_THEORY:
        _require(char not in body, where, f"{field} must not contain {char!r} (breaks Telegram Markdown)")
    _require(body.count("*") % 2 == 0, where, f'{field} has an unbalanced "*"')


def _optional_text(item: dict, field: str, where: str) -> str | None:
    value = item.get(field)
    _require(value is None or (isinstance(value, str) and value.strip()), where, f'"{field}" must be a non-empty string')
    return value.strip() if value else None


def _parse_theory(raw: list, source: str) -> list[TheoryBlock]:
    _require(isinstance(raw, list) and raw, source, '"theory" must be a non-empty list')
    blocks = []
    for i, item in enumerate(raw, start=1):
        where = f"{source} theory[{i}]"
        _require(isinstance(item, dict), where, "must be an object")
        title, body = item.get("title"), item.get("body")
        _require(isinstance(title, str) and title.strip(), where, '"title" is required')
        _require(isinstance(body, str) and body.strip(), where, '"body" is required')
        _check_markdown_safe(body, where, "body")
        title_uk = _optional_text(item, "title_uk", where)
        body_uk = _optional_text(item, "body_uk", where)
        _require((title_uk is None) == (body_uk is None), where, '"title_uk" and "body_uk" go together')
        if body_uk:
            _check_markdown_safe(body_uk, where, "body_uk")
        blocks.append(TheoryBlock(title=title.strip(), body=body.strip(), title_uk=title_uk, body_uk=body_uk))
    return blocks


def _parse_exercise(item: dict, source: str, seen_refs: set[str]) -> GrammarExercise:
    ref = item.get("ref")
    where = f"{source} exercise {ref!r}"
    _require(isinstance(ref, str) and ref.strip(), where, '"ref" is required')
    _require(":" not in ref, where, '"ref" must not contain ":" (it is embedded in callback data)')
    _require(ref not in seen_refs, where, "duplicate ref")
    seen_refs.add(ref)

    exercise_type = item.get("type")
    known = TEXT_EXERCISE_TYPES | {EXERCISE_MULTIPLE_CHOICE, EXERCISE_MATCHING}
    _require(exercise_type in known, where, f'"type" must be one of {sorted(known)}')
    prompt = item.get("prompt")
    _require(isinstance(prompt, str) and prompt.strip(), where, '"prompt" is required')
    explanation = _optional_text(item, "explanation", where)
    prompt_uk = _optional_text(item, "prompt_uk", where)
    explanation_uk = _optional_text(item, "explanation_uk", where)

    if exercise_type == EXERCISE_MULTIPLE_CHOICE:
        options = _string_list(item.get("options"), where, "options")
        correct_index = item.get("correct_index")
        _require(
            isinstance(correct_index, int) and 0 <= correct_index < len(options),
            where,
            '"correct_index" must be a valid index into "options"',
        )
        return GrammarExercise(
            ref=ref,
            exercise_type=exercise_type,
            prompt=prompt.strip(),
            answers=[options[correct_index]],
            explanation=explanation,
            options=options,
            correct_index=correct_index,
            prompt_uk=prompt_uk,
            explanation_uk=explanation_uk,
        )

    if exercise_type == EXERCISE_MATCHING:
        return _parse_matching(item, where, prompt.strip(), explanation, prompt_uk, explanation_uk)

    answers = _string_list(item.get("answers"), where, "answers")
    if exercise_type == EXERCISE_FILL_BLANK:
        _require("___" in prompt, where, 'fill_blank prompt must contain "___"')
    return GrammarExercise(
        ref=ref,
        exercise_type=exercise_type,
        prompt=prompt.strip(),
        answers=answers,
        explanation=explanation,
        prompt_uk=prompt_uk,
        explanation_uk=explanation_uk,
    )


def _parse_matching(
    item: dict, where: str, prompt: str, explanation: str | None, prompt_uk: str | None, explanation_uk: str | None
) -> GrammarExercise:
    """Numbered "items" matched to lettered "options"; "answers" holds one
    option letter per item ("a" = options[0])."""
    items = _string_list(item.get("items"), where, "items")
    options = _string_list(item.get("options"), where, "options")
    _require(len(options) <= 26, where, "at most 26 options (a-z)")
    answers = _string_list(item.get("answers"), where, "answers")
    _require(len(answers) == len(items), where, '"answers" needs one letter per item')
    letters = [chr(ord("a") + i) for i in range(len(options))]
    _require(all(a in letters for a in answers), where, f'"answers" must be option letters {letters[0]}-{letters[-1]}')
    item_start = item.get("item_start", 1)
    _require(isinstance(item_start, int) and item_start >= 1, where, '"item_start" must be an integer >= 1')
    items_uk = item.get("items_uk")
    options_uk = item.get("options_uk")
    if items_uk is not None:
        _require(len(_string_list(items_uk, where, "items_uk")) == len(items), where, '"items_uk" must match "items"')
    if options_uk is not None:
        _require(
            len(_string_list(options_uk, where, "options_uk")) == len(options), where, '"options_uk" must match "options"'
        )
    return GrammarExercise(
        ref=item["ref"],
        exercise_type=EXERCISE_MATCHING,
        prompt=prompt,
        answers=answers,
        explanation=explanation,
        options=options,
        prompt_uk=prompt_uk,
        explanation_uk=explanation_uk,
        items=items,
        item_start=item_start,
        items_uk=items_uk,
        options_uk=options_uk,
    )


def load_unit_file(path: Path) -> UnitContent:
    source = path.name
    match = _UNIT_FILE_RE.match(path.name)
    _require(match is not None, source, "file name must look like unit_001.json")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ContentError(f"{source}: invalid JSON ({e})") from e
    _require(isinstance(raw, dict), source, "top level must be an object")

    unit = raw.get("unit")
    _require(unit == int(match.group(1)), source, '"unit" must equal the number in the file name')
    title = raw.get("title")
    _require(isinstance(title, str) and title.strip(), source, '"title" is required')
    version = raw.get("version")
    _require(isinstance(version, int) and version >= 1, source, '"version" must be an integer >= 1')

    theory = _parse_theory(raw.get("theory"), source)
    raw_exercises = raw.get("exercises")
    _require(isinstance(raw_exercises, list) and raw_exercises, source, '"exercises" must be a non-empty list')
    seen: set[str] = set()
    exercises = []
    for item in raw_exercises:
        _require(isinstance(item, dict), source, "every exercise must be an object")
        exercises.append(_parse_exercise(item, source, seen))
    return UnitContent(unit=unit, title=title.strip(), version=version, theory=theory, exercises=exercises)


def sync_content(repo: GrammarRepository, directory: Path = CONTENT_DIR) -> list[int]:
    """Loads every unit file whose version differs from what the database
    holds. Returns the unit numbers that were (re)loaded. A malformed file
    raises ContentError - better to fail loudly at startup than to serve half
    a unit."""
    loaded = []
    if not directory.is_dir():
        return loaded
    for path in sorted(directory.glob("unit_*.json")):
        content = load_unit_file(path)
        if repo.apply_unit_content(content):
            loaded.append(content.unit)
            logger.info("Loaded grammar content for unit %s (version %s)", content.unit, content.version)
    return loaded
