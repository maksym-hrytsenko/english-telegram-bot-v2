from core.common.i18n import t
import re

from core.common.ai.provider import Exercise, Feedback
from core.common.text_match import fuzzy_match
from dataclasses import dataclass

from core.grammar.models import EXERCISE_FILL_BLANK, EXERCISE_MATCHING, GrammarExercise


def check_multiple_choice(exercise: Exercise, chosen_index: int) -> Feedback:
    correct = chosen_index == exercise.correct_index
    correct_text = (
        exercise.options[exercise.correct_index]
        if exercise.options and exercise.correct_index is not None
        else ""
    )
    message = t('Правильно!') if correct else t('Неправильно. Правильна відповідь: {correct_text}', correct_text=correct_text)
    return Feedback(correct=correct, message=message)


def check_fill_blank(exercise: Exercise, answer: str) -> Feedback:
    correct = fuzzy_match(answer, exercise.correct_answer or "")
    message = t('Правильно!') if correct else t('Неправильно. Правильна відповідь: {correct_answer}', correct_answer=exercise.correct_answer)
    return Feedback(correct=correct, message=message)


# ----------------------------------------------------------------------
# Curated exercises (content/grammar/*.json): strict local checking, no AI.
#
# Deliberately NOT fuzzy: for grammar the difference between "is working" and
# "are working" is exactly what is being tested, and a similarity ratio would
# let it through. Instead both sides are folded to one canonical form
# (case, spacing, trailing punctuation, apostrophes, contractions), so
# "I'm not working" == "i am not working." but "is" != "are".
# ----------------------------------------------------------------------

_SUBJECTS_WITH_IS = r"(?:he|she|it|that|what|there|here|who|where|how|this)"
_CONTRACTIONS = [
    (r"\bcan't\b", "cannot"),
    (r"\bwon't\b", "will not"),
    (r"\bshan't\b", "shall not"),
    (r"\bain't\b", "am not"),
    (r"n't\b", " not"),
    (rf"\b({_SUBJECTS_WITH_IS})'s\b", r"\1 is"),
    (r"'m\b", " am"),
    (r"'re\b", " are"),
    (r"'ve\b", " have"),
    (r"'ll\b", " will"),
]
_BLANK = "___"
_BRACKET_HINT = re.compile(r"\s*\([^)]*\)")


def canonical_answer(text: str) -> str:
    text = text.strip().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    text = text.lower().strip(" \t\n\"")
    text = text.rstrip(".!?").strip()
    text = text.replace(",", " ")  # "Yes, I do" == "Yes I do"
    for pattern, replacement in _CONTRACTIONS:
        text = re.sub(pattern, replacement, text)
    return " ".join(text.split())


def accepted_answers(exercise: GrammarExercise) -> list[str]:
    """The listed answers, plus - for fill_blank - the whole sentence with the
    blank filled in, so typing either "is sleeping" or "The baby is sleeping."
    is accepted."""
    accepted = list(exercise.answers)
    if exercise.exercise_type == EXERCISE_FILL_BLANK and _BLANK in exercise.prompt:
        # The prompt may open with the task's instruction; the sentence itself is the last paragraph.
        sentence = exercise.prompt.split("\n\n")[-1]
        stem = _BRACKET_HINT.sub("", sentence)
        accepted += [stem.replace(_BLANK, answer, 1) for answer in exercise.answers]
    return accepted


def check_curated_text(exercise: GrammarExercise, answer: str) -> Feedback:
    given = canonical_answer(answer)
    correct = bool(given) and any(given == canonical_answer(a) for a in accepted_answers(exercise))
    return _curated_feedback(exercise, correct, answer.strip())


def check_curated_choice(exercise: GrammarExercise, chosen_index: int) -> Feedback:
    correct = chosen_index == exercise.correct_index
    chosen = ""
    if exercise.options and 0 <= chosen_index < len(exercise.options):
        chosen = exercise.options[chosen_index]
    return _curated_feedback(exercise, correct, chosen)


def _curated_feedback(exercise: GrammarExercise, correct: bool, given: str) -> Feedback:
    """English feedback (the default language of the material). The Ukrainian
    version of the explanation is offered separately, on request."""
    if correct:
        message = "Correct!"
    else:
        shown = " / ".join(exercise.answers)
        message = f"Incorrect.\nYour answer: {given}\nCorrect answer: {shown}"
    if exercise.explanation:
        message += f"\n\n💡 {exercise.explanation}"
    return Feedback(correct=correct, message=message)


# ----------------------------------------------------------------------
# Matching (two columns, answered as "2e 3g 4a ...")
# ----------------------------------------------------------------------

# Option letters typed without switching to the Latin layout: a Cyrillic
# letter that looks or sounds like the Latin one (а б с/ц д е ф г х).
_CYRILLIC_LETTERS = str.maketrans('абсцдефгх', "abccdefgh")
_PAIR = re.compile(r"(\d+)\s*[-–—.:)=>→]*\s*([a-z])(?![a-z])")
_LONE_LETTER = re.compile(r"(?<![a-z])([a-z])(?![a-z])")


def parse_matching_answer(text: str, labels: list[int], option_count: int) -> dict[int, str]:
    """Reads "2e 3g 4a", "2-e, 3 g", "2) e" ... into {2: "e", 3: "g", ...}.
    Without any numbers, a plain run of letters ("e g a d h b c" or "egadhbc")
    is taken in item order when there is exactly one letter per item. Pairs
    for unknown item numbers or letters beyond the options are dropped."""
    text = text.lower().translate(_CYRILLIC_LETTERS)
    valid_letters = {chr(ord("a") + i) for i in range(option_count)}
    pairs = _PAIR.findall(text)
    if pairs:
        result = {int(number): letter for number, letter in pairs}
    else:
        letters = _LONE_LETTER.findall(text)
        if len(letters) != len(labels):
            compact = text.replace(" ", "").replace(",", "")
            letters = list(compact) if compact.isalpha() else []
        result = dict(zip(labels, letters)) if len(letters) == len(labels) else {}
    return {n: letter for n, letter in result.items() if n in labels and letter in valid_letters}


@dataclass
class MatchingFeedback:
    complete: bool  # False: some items have no answer yet - ask again, nothing is graded
    missing: list[int]
    correct: bool
    message: str


def check_matching(exercise: GrammarExercise, answer: str) -> MatchingFeedback:
    labels = exercise.item_labels()
    given = parse_matching_answer(answer, labels, len(exercise.options or []))
    missing = [n for n in labels if n not in given]
    if missing:
        return MatchingFeedback(complete=False, missing=missing, correct=False, message="")

    lines, right = [], 0
    for n, expected in zip(labels, exercise.answers):
        if given[n] == expected:
            right += 1
            lines.append(f"{n} → {given[n]} ✓")
        else:
            lines.append(f"{n} → {given[n]} ✗ correct: {expected}")
    correct = right == len(labels)
    head = "Correct!" if correct else f"Incorrect: {right} of {len(labels)} right."
    message = head + "\n\n" + "\n".join(lines)
    wrong = [(n, e) for n, e in zip(labels, exercise.answers) if given[n] != e]
    if wrong:
        message += "\n\n" + "\n".join(matching_pair_text(exercise, n, e) for n, e in wrong)
    if exercise.explanation:
        message += f"\n\n💡 {exercise.explanation}"
    return MatchingFeedback(complete=True, missing=[], correct=correct, message=message)


def matching_pair_text(exercise: GrammarExercise, number: int, letter: str) -> str:
    item = exercise.items[number - exercise.item_start]
    option = exercise.options[ord(letter) - ord("a")]
    return f"{number} {item} → {letter} {option}"


def matching_answer_key(exercise: GrammarExercise) -> str:
    return " ".join(f"{n}{letter}" for n, letter in zip(exercise.item_labels(), exercise.answers))


def matching_columns(items: list[str], options: list[str], item_start: int) -> str:
    numbered = "\n".join(f"{item_start + i}  {text}" for i, text in enumerate(items))
    lettered = "\n".join(f"{chr(ord('a') + i)}  {text}" for i, text in enumerate(options))
    return f"{numbered}\n\n{lettered}"


def correct_answer_text(exercise: GrammarExercise) -> str:
    if exercise.exercise_type == EXERCISE_MATCHING:
        return matching_answer_key(exercise)
    return " / ".join(exercise.answers)
