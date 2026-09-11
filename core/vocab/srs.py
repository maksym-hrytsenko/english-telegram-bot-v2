from datetime import date, timedelta

from core.vocab.models import STATUS_LEARNING, STATUS_REVIEW


def compute_quality(mc_correct: bool, write_correct: bool, sentence_correct: bool) -> int:
    """Derive the 0-5 SM-2 quality score for a word from today's exercise
    results, per SPEC.md section 6: MC wrong -> 1; MC right, write wrong -> 3;
    write right -> 5; correct sentence usage -> +1 (capped at 5). Implemented
    as min(mc_score, write_score) + sentence_bonus, which reduces to exactly
    those three cases.
    """
    mc_score = 5 if mc_correct else 1
    write_score = 5 if write_correct else 3
    base = min(mc_score, write_score)
    bonus = 1 if sentence_correct else 0
    return min(5, base + bonus)


def update_sm2(
    interval: int,
    ease_factor: float,
    repetitions: int,
    quality: int,
    today: date,
) -> tuple[int, float, int, date]:
    """Simplified SM-2 update, per SPEC.md section 6. Returns
    (new_interval, new_ease_factor, new_repetitions, new_due_date)."""
    if quality < 3:
        repetitions = 0
        interval = 1
    else:
        if repetitions == 0:
            interval = 1
        elif repetitions == 1:
            interval = 6
        else:
            interval = round(interval * ease_factor)
        repetitions += 1

    ease_factor = max(1.3, ease_factor + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02)))
    due_date = today + timedelta(days=interval)
    return interval, ease_factor, repetitions, due_date


def status_for_repetitions(repetitions: int) -> str:
    return STATUS_LEARNING if repetitions < 2 else STATUS_REVIEW
