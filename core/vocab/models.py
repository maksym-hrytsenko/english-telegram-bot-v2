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
    # Set only by the user marking the word "learned" by hand (never by SM-2):
    # a word stays in the daily pack until then, however often it is repeated.
    learned_at: datetime | None = None
    # When to use this word vs a similar one (say/tell...); None for most words.
    usage_note: str | None = None

    @property
    def is_learned(self) -> bool:
        return self.learned_at is not None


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


PACK_ACTIVE = "active"
PACK_COMPLETED = "completed"


@dataclass
class WordPack:
    """The current 20-word pack for the 4 study modes (SPEC.md 6.1) - not
    tied to a date, unlike Session above (which only the deprecated "full
    cycle" mode still uses). Stays exactly the same, every word every time,
    across as many mode runs as the user wants - no per-word progress is
    tracked against it. It ends only when the user taps "✅ Пакет вивчено"
    (which learns the whole pack at once and starts a new one), never one
    word at a time from inside a mode."""

    id: int
    user_id: int
    word_ids: list[int]
    status: str
    created_at: datetime | None
    completed_at: datetime | None

    @property
    def is_active(self) -> bool:
        return self.status == PACK_ACTIVE


SENTENCE_PREPARED = "prepared"
SENTENCE_AI = "ai"
# FakeProvider output (no API key): never kept past a restart, see sentences.sync_content
SENTENCE_FAKE = "fake"


@dataclass
class WordSentence:
    """One "fill the blank" sentence of a word (SPEC.md 6.2 #4): `sentence`
    has exactly one "___" where `answer` (the word in the exact form the
    sentence needs, e.g. "went" for "go") goes; `translation` is the whole
    sentence in Ukrainian."""

    id: int
    word_id: int
    order_index: int
    sentence: str
    answer: str
    translation: str
    source: str
    times_shown: int = 0
    last_shown_at: datetime | None = None
