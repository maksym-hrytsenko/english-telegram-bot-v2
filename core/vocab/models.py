from dataclasses import dataclass
from datetime import date, datetime

STATUS_NEW = "new"
STATUS_LEARNING = "learning"
STATUS_REVIEW = "review"

STAGE_FLASHCARDS = "flashcards"
STAGE_MULTIPLE_CHOICE = "multiple_choice"
STAGE_WRITE = "write"
STAGE_SENTENCES = "sentences"
STAGE_READING = "reading"

# Order the daily session moves through. STAGE_READING has no successor here:
# finishing it goes through finalize_session()/completed_at, not a further stage.
STAGE_ORDER = [
    STAGE_FLASHCARDS,
    STAGE_MULTIPLE_CHOICE,
    STAGE_WRITE,
    STAGE_SENTENCES,
    STAGE_READING,
]

EXERCISE_FLASHCARD = "flashcard"
EXERCISE_MULTIPLE_CHOICE = "multiple_choice"
EXERCISE_WRITE = "write"
EXERCISE_SENTENCE = "sentence"


@dataclass
class Word:
    id: int
    user_id: int
    english: str
    translation: str
    example: str | None
    status: str
    interval: int
    ease_factor: float
    repetitions: int
    due_date: date | None
    last_reviewed_at: datetime | None
    created_at: datetime | None


@dataclass
class Session:
    id: int
    user_id: int
    date: date
    new_word_ids: list[int]
    review_word_ids: list[int]
    stage: str
    completed_at: datetime | None

    @property
    def all_word_ids(self) -> list[int]:
        return self.new_word_ids + self.review_word_ids
