from dataclasses import dataclass
from datetime import datetime

STATUS_NOT_STARTED = "not_started"
STATUS_LEARNING = "learning"
STATUS_MASTERED = "mastered"

MASTERY_STREAK = 5

EXERCISE_FILL_BLANK = "fill_blank"
EXERCISE_MULTIPLE_CHOICE = "multiple_choice"
EXERCISE_ERROR_CORRECTION = "error_correction"
EXERCISE_TRANSFORM = "transform"

EXERCISE_TYPES = [
    EXERCISE_FILL_BLANK,
    EXERCISE_MULTIPLE_CHOICE,
    EXERCISE_ERROR_CORRECTION,
    EXERCISE_TRANSFORM,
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
    correct_streak: int
    last_practiced_at: datetime | None
