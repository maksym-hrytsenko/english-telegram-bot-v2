from datetime import date

from core.vocab.models import STATUS_LEARNING, STATUS_REVIEW
from core.vocab.srs import compute_quality, status_for_repetitions, update_sm2


def test_compute_quality_mc_wrong_gives_low_base():
    assert compute_quality(mc_correct=False, write_correct=True, sentence_correct=False) == 1


def test_compute_quality_mc_wrong_bonus_still_applies_capped():
    # base=1 (mc wrong) + sentence bonus 1 = 2 - still counts as a failure (<3) for SM-2 purposes
    assert compute_quality(mc_correct=False, write_correct=True, sentence_correct=True) == 2


def test_compute_quality_mc_right_write_wrong():
    assert compute_quality(mc_correct=True, write_correct=False, sentence_correct=False) == 3


def test_compute_quality_write_right():
    assert compute_quality(mc_correct=True, write_correct=True, sentence_correct=False) == 5


def test_compute_quality_sentence_bonus_capped_at_five():
    assert compute_quality(mc_correct=True, write_correct=True, sentence_correct=True) == 5


def test_compute_quality_sentence_bonus_lifts_low_base():
    assert compute_quality(mc_correct=True, write_correct=False, sentence_correct=True) == 4


def test_update_sm2_first_success_interval_is_one_day():
    interval, ease, reps, due = update_sm2(
        interval=0, ease_factor=2.5, repetitions=0, quality=5, today=date(2026, 1, 1)
    )
    assert interval == 1
    assert reps == 1
    assert due == date(2026, 1, 2)
    assert ease > 2.5


def test_update_sm2_second_success_interval_is_six_days():
    interval, ease, reps, due = update_sm2(
        interval=1, ease_factor=2.5, repetitions=1, quality=5, today=date(2026, 1, 1)
    )
    assert interval == 6
    assert reps == 2


def test_update_sm2_third_success_multiplies_by_ease_factor():
    interval, ease, reps, due = update_sm2(
        interval=6, ease_factor=2.5, repetitions=2, quality=4, today=date(2026, 1, 1)
    )
    assert interval == round(6 * 2.5)
    assert reps == 3


def test_update_sm2_failure_resets_repetitions_and_interval():
    interval, ease, reps, due = update_sm2(
        interval=20, ease_factor=2.2, repetitions=4, quality=1, today=date(2026, 1, 1)
    )
    assert interval == 1
    assert reps == 0
    assert due == date(2026, 1, 2)


def test_update_sm2_ease_factor_has_a_floor():
    _, ease, _, _ = update_sm2(interval=1, ease_factor=1.3, repetitions=0, quality=0, today=date(2026, 1, 1))
    assert ease == 1.3


def test_status_for_repetitions():
    assert status_for_repetitions(0) == STATUS_LEARNING
    assert status_for_repetitions(1) == STATUS_LEARNING
    assert status_for_repetitions(2) == STATUS_REVIEW
    assert status_for_repetitions(10) == STATUS_REVIEW
