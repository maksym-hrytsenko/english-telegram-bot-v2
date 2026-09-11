from core.common.ai.provider import Exercise, Feedback
from core.common.text_match import fuzzy_match


def check_multiple_choice(exercise: Exercise, chosen_index: int) -> Feedback:
    correct = chosen_index == exercise.correct_index
    correct_text = (
        exercise.options[exercise.correct_index]
        if exercise.options and exercise.correct_index is not None
        else ""
    )
    message = "Правильно!" if correct else f"Неправильно. Правильна відповідь: {correct_text}"
    return Feedback(correct=correct, message=message)


def check_fill_blank(exercise: Exercise, answer: str) -> Feedback:
    correct = fuzzy_match(answer, exercise.correct_answer or "")
    message = "Правильно!" if correct else f"Неправильно. Правильна відповідь: {exercise.correct_answer}"
    return Feedback(correct=correct, message=message)
