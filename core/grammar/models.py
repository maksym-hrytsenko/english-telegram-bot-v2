from dataclasses import dataclass
from datetime import datetime

STATUS_NOT_STARTED = "not_started"
STATUS_LEARNING = "learning"
# Set only by the user pressing "complete unit" - never automatically.
STATUS_COMPLETED = "completed"

EXERCISE_FILL_BLANK = "fill_blank"
EXERCISE_MULTIPLE_CHOICE = "multiple_choice"
EXERCISE_ERROR_CORRECTION = "error_correction"
EXERCISE_TRANSFORM = "transform"
# Two numbered/lettered columns shown at once; answered as "2e 3g 4a ...".
EXERCISE_MATCHING = "matching"

EXERCISE_TYPES = [
    EXERCISE_FILL_BLANK,
    EXERCISE_MULTIPLE_CHOICE,
    EXERCISE_ERROR_CORRECTION,
    EXERCISE_TRANSFORM,
    EXERCISE_MATCHING,
]

# Checked locally against the cached correct answer/options from generation.
DETERMINISTIC_EXERCISE_TYPES = {EXERCISE_FILL_BLANK, EXERCISE_MULTIPLE_CHOICE}


@dataclass
class GrammarTopic:
    id: int
    title: str
    rule_text: str | None
    examples: str | None
    order_index: int
    status: str
    correct_streak: int  # legacy: no longer updated (completion is manual, see repository.complete_topic)
    last_practiced_at: datetime | None
    content_version: int | None = None  # set once curated content is loaded for this topic
    completed_at: datetime | None = None


@dataclass
class TheoryBlock:
    """One titled section of a unit's explanation (shown in order). English
    is the default; the translation is shown only on request. The *_uk fields
    hold the translation in the user's language: GrammarRepository swaps in
    another language (Russian) there, falling back to Ukrainian."""

    title: str
    body: str
    title_uk: str | None = None
    body_uk: str | None = None


@dataclass
class GrammarExercise:
    """One curated exercise, checked locally (see grammar/exercises.py).

    prompt/explanation are English (the default); the *_uk fields are optional
    translations - in the user's language once loaded by GrammarRepository
    (Ukrainian when there is no translation into it). `ref` is the stable id from the content file ("1.3") - attempts are logged
    against it, so it survives re-loading a corrected content file.
    """

    ref: str
    exercise_type: str
    prompt: str
    answers: list[str]  # accepted answers (text types); multiple_choice: the correct option; matching: one letter per item
    explanation: str | None = None
    options: list[str] | None = None  # multiple_choice; matching: the lettered column (a, b, c, ...)
    correct_index: int | None = None  # multiple_choice
    prompt_uk: str | None = None  # Ukrainian translation of the task, shown on request
    explanation_uk: str | None = None
    items: list[str] | None = None  # matching: the numbered column
    item_start: int = 1  # matching: number of the first item (the book's example takes 1)
    items_uk: list[str] | None = None  # matching
    options_uk: list[str] | None = None  # matching

    def item_labels(self) -> list[int]:
        return [self.item_start + i for i in range(len(self.items or []))]
