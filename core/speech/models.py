"""What the AI says about one spoken (or typed) utterance in "🎙 Говоріння"."""

from dataclasses import dataclass, field

from core.writing.models import WritingError


@dataclass
class SpeechReview:
    summary: str
    errors: list[WritingError] = field(default_factory=list)
    natural: str = ""  # the same thing said correctly and naturally


def speech_review_from_dict(data) -> SpeechReview | None:
    """Validates the AI's JSON (format in ClaudeProvider.review_speech). None
    when it isn't usable at all; a malformed error item is dropped."""
    if not isinstance(data, dict) or not any(k in data for k in ("summary", "errors", "natural")):
        return None
    errors = []
    for item in data.get("errors") or []:
        if isinstance(item, dict) and item.get("fragment") and item.get("correction"):
            errors.append(WritingError(
                fragment=str(item["fragment"]).strip(),
                correction=str(item["correction"]).strip(),
                explanation=str(item.get("explanation") or "").strip(),
            ))
    return SpeechReview(
        summary=str(data.get("summary") or "").strip(),
        errors=errors,
        natural=str(data.get("natural") or "").strip(),
    )
