import difflib

FUZZY_MATCH_THRESHOLD = 0.85


def normalize(text: str) -> str:
    return " ".join(text.strip().lower().split())


def fuzzy_match(answer: str, expected: str, threshold: float = FUZZY_MATCH_THRESHOLD) -> bool:
    """Case/whitespace-insensitive match, tolerant of small typos via
    difflib.SequenceMatcher ratio, per SPEC.md section 6."""
    normalized_answer = normalize(answer)
    if not normalized_answer:
        return False
    normalized_expected = normalize(expected)
    ratio = difflib.SequenceMatcher(None, normalized_answer, normalized_expected).ratio()
    return ratio >= threshold
