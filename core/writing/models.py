from dataclasses import dataclass, field
from datetime import datetime

KIND_TOPIC = "topic"  # "📝 Текст на тему": a topic + 5 words to use, 80-150 words
KIND_PACK = "pack"  # "🧱 Текст зі словами пакета": any story with 5-8 pack words, 50+ words

CRITERIA = (
    ("task", "Виконання завдання"),
    ("grammar", "Граматика"),
    ("vocabulary", "Лексика"),
    ("coherence", "Зв'язність"),
)
MAX_PER_CRITERION = 5


@dataclass
class WritingTask:
    kind: str
    topic_en: str
    topic_uk: str
    target_words: list[str]
    min_words: int
    max_words: int | None


@dataclass
class WritingError:
    fragment: str
    correction: str
    explanation: str


@dataclass
class WordUsage:
    word: str
    used: bool
    correct: bool
    comment: str = ""


@dataclass
class WritingReview:
    """What the AI says about one text. Scores are 0-5 per CRITERIA key."""

    scores: dict[str, int]
    level: str
    summary: str
    errors: list[WritingError] = field(default_factory=list)
    word_usage: list[WordUsage] = field(default_factory=list)
    corrected_text: str = ""

    @property
    def total(self) -> int:
        return sum(self.scores.get(key, 0) for key, _ in CRITERIA)

    @property
    def max_total(self) -> int:
        return MAX_PER_CRITERION * len(CRITERIA)


@dataclass
class WritingSubmission:
    id: int
    kind: str
    topic: str
    word_count: int
    score_total: int | None
    level: str | None
    created_at: datetime


def _clamp_score(value) -> int:
    try:
        return max(0, min(MAX_PER_CRITERION, int(round(float(value)))))
    except (TypeError, ValueError):
        return 0


def review_from_dict(data, target_words: list[str]) -> WritingReview | None:
    """Validates the AI's JSON (format in ClaudeProvider.review_writing).
    None when it isn't usable at all; partial junk (a malformed error item)
    is dropped instead of failing the whole review."""
    if not isinstance(data, dict) or not isinstance(data.get("scores"), dict):
        return None
    scores = {key: _clamp_score(data["scores"].get(key)) for key, _ in CRITERIA}
    errors = []
    for item in data.get("errors") or []:
        if isinstance(item, dict) and item.get("fragment") and item.get("correction"):
            errors.append(
                WritingError(
                    fragment=str(item["fragment"]).strip(),
                    correction=str(item["correction"]).strip(),
                    explanation=str(item.get("explanation") or "").strip(),
                )
            )
    usage_by_word = {}
    for item in data.get("word_usage") or []:
        if isinstance(item, dict) and item.get("word"):
            usage_by_word[str(item["word"]).strip().lower()] = item
    usage = []
    for word in target_words:
        item = usage_by_word.get(word.lower(), {})
        usage.append(
            WordUsage(
                word=word,
                used=bool(item.get("used", False)),
                correct=bool(item.get("correct", False)),
                comment=str(item.get("comment") or "").strip(),
            )
        )
    return WritingReview(
        scores=scores,
        level=str(data.get("level") or "").strip()[:5],
        summary=str(data.get("summary") or "").strip(),
        errors=errors,
        word_usage=usage,
        corrected_text=str(data.get("corrected_text") or "").strip(),
    )
