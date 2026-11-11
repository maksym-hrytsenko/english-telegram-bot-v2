"""Comparing a typed answer with the expected one.

Spelling counts: for vocabulary the whole point is to remember how a word is
written, so "patince" for "patience" is NOT accepted (it used to be, via a
0.85 similarity ratio). What is still forgiven is formatting only: case,
extra spaces, punctuation at the edges, curly vs straight apostrophes.

A wrong answer that is only 1-2 letters away is a "near miss": still wrong,
but the bot says "almost" and shows where the letters differ
(`grade_answer` / `spelling_hint`).
"""

from core.common.i18n import t
import difflib

FUZZY_MATCH_THRESHOLD = 0.85

CORRECT = "correct"
NEAR = "near"
WRONG = "wrong"

_EDGE_PUNCTUATION = " .,!?;:\"'«»“”()…"


def normalize(text: str) -> str:
    text = (text or "").replace("’", "'").replace("‘", "'").replace("`", "'")
    text = " ".join(text.strip().lower().split())
    return text.strip(_EDGE_PUNCTUATION)


def exact_match(answer: str, expected: str) -> bool:
    normalized_answer = normalize(answer)
    return bool(normalized_answer) and normalized_answer == normalize(expected)


def edit_distance(a: str, b: str) -> int:
    """Damerau-Levenshtein (optimal string alignment): a swapped pair of
    neighbouring letters ("teh") is one typo, not two."""
    rows, cols = len(a) + 1, len(b) + 1
    d = [[0] * cols for _ in range(rows)]
    for i in range(rows):
        d[i][0] = i
    for j in range(cols):
        d[0][j] = j
    for i in range(1, rows):
        for j in range(1, cols):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


def _near_limit(expected: str) -> int:
    return 1 if len(expected) <= 6 else 2


def grade_answer(answer: str, expected: str) -> str:
    """CORRECT (same after formatting), NEAR (a 1-2 letter slip) or WRONG."""
    a, e = normalize(answer), normalize(expected)
    if not a:
        return WRONG
    if a == e:
        return CORRECT
    if len(e) >= 3 and edit_distance(a, e) <= _near_limit(e):
        return NEAR
    return WRONG


def spelling_hint(answer: str, expected: str) -> str:
    """Human description of how `answer` differs from `expected`, e.g.
    "пропущено «e»" - for the "almost" message."""
    a, e = normalize(answer), normalize(expected)
    notes = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, e, autojunk=False).get_opcodes():
        if tag == "insert":
            notes.append(t('пропущено «{v}»', v=e[j1:j2]))
        elif tag == "delete":
            notes.append(t('зайве «{v}»', v=a[i1:i2]))
        elif tag == "replace":
            notes.append(t('«{v}» замість «{v2}»', v=a[i1:i2], v2=e[j1:j2]))
    return ", ".join(notes)


def fuzzy_match(answer: str, expected: str, threshold: float = FUZZY_MATCH_THRESHOLD) -> bool:
    """Case/whitespace-insensitive match, tolerant of small typos via
    difflib.SequenceMatcher ratio. Used only where the answer is a free
    phrase and spelling isn't what's being trained (AI grammar exercises);
    vocabulary uses `grade_answer`."""
    normalized_answer = normalize(answer)
    if not normalized_answer:
        return False
    normalized_expected = normalize(expected)
    ratio = difflib.SequenceMatcher(None, normalized_answer, normalized_expected).ratio()
    return ratio >= threshold
