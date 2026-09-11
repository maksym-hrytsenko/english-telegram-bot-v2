from datetime import date

from core.common import clock
from core.vocab import srs
from core.vocab.models import STAGE_FLASHCARDS, Session, Word
from core.vocab.repository import VocabRepository

NEW_WORDS_PER_DAY = 10
REVIEW_WORDS_PER_DAY = 10

# Per-user transient state for the exercise flow currently in progress
# (generated MC options, sentence groups, collected results, ...). Coarse:
# a restart just re-derives it from scratch for the current DB `stage`.
_runtime: dict[int, dict] = {}


def get_runtime(user_id: int) -> dict:
    return _runtime.setdefault(user_id, {})


def clear_runtime(user_id: int) -> None:
    _runtime.pop(user_id, None)


def build_session_word_pools(repo: VocabRepository, user_id: int, today: date) -> tuple[list[Word], list[Word]]:
    """(new_words, review_words) per SPEC.md section 6's 3-tier rule:
    1) due words (lowest ease_factor first), 2) nearest upcoming due_date if
    short, 3) new words as a last-resort filler on days without history yet.
    """
    review_pool = repo.get_due_words(user_id, today, limit=REVIEW_WORDS_PER_DAY)

    if len(review_pool) < REVIEW_WORDS_PER_DAY:
        exclude_ids = {w.id for w in review_pool}
        review_pool += repo.get_upcoming_words(
            user_id, exclude_ids, limit=REVIEW_WORDS_PER_DAY - len(review_pool)
        )

    borrowed_new_ids: set[int] = set()
    if len(review_pool) < REVIEW_WORDS_PER_DAY:
        exclude_ids = {w.id for w in review_pool}
        filler = repo.get_new_words(user_id, exclude_ids, limit=REVIEW_WORDS_PER_DAY - len(review_pool))
        review_pool += filler
        borrowed_new_ids = {w.id for w in filler}

    new_pool = repo.get_new_words(user_id, borrowed_new_ids, limit=NEW_WORDS_PER_DAY)
    return new_pool, review_pool


def get_or_create_today_session(repo: VocabRepository, user_id: int) -> Session:
    today = clock.today()
    existing = repo.get_session_by_date(user_id, today)
    if existing:
        return existing
    new_words, review_words = build_session_word_pools(repo, user_id, today)
    return repo.create_session(
        user_id=user_id,
        d=today,
        new_word_ids=[w.id for w in new_words],
        review_word_ids=[w.id for w in review_words],
        stage=STAGE_FLASHCARDS,
    )


def finalize_session(repo: VocabRepository, session: Session, word_results: dict[int, dict]) -> None:
    """Runs the end-of-day SM-2 update for every word in the session.
    `word_results` maps word_id -> {"mc_correct", "write_correct", "sentence_correct"}.
    Not called at all for a free practice replay (no SRS effect, per spec)."""
    today = clock.today()
    for word_id in session.all_word_ids:
        result = word_results.get(word_id, {})
        quality = srs.compute_quality(
            mc_correct=result.get("mc_correct", False),
            write_correct=result.get("write_correct", False),
            sentence_correct=result.get("sentence_correct", False),
        )
        word = repo.get_word(word_id)
        if word is None:
            continue
        interval, ease_factor, repetitions, due_date = srs.update_sm2(
            interval=word.interval,
            ease_factor=word.ease_factor,
            repetitions=word.repetitions,
            quality=quality,
            today=today,
        )
        repo.update_srs_fields(
            word_id,
            interval=interval,
            ease_factor=ease_factor,
            repetitions=repetitions,
            due_date=due_date,
            status=srs.status_for_repetitions(repetitions),
            last_reviewed_at=clock.now(),
        )
    repo.mark_completed(session.id, clock.now())
