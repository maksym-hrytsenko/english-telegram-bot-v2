from core.common import clock
from core.vocab import srs
from core.vocab.models import STAGE_FLASHCARDS, Session, Word, WordPack
from core.vocab.repository import VocabRepository

NEW_WORDS_PER_DAY = 10
LEARNED_WORDS_PER_DAY = 10

# Per-user transient state for the exercise flow currently in progress
# (generated MC options, sentence groups, collected results, ...). Coarse:
# a restart just re-derives it from scratch for the current DB `stage`.
_runtime: dict[int, dict] = {}


def get_runtime(user_id: int) -> dict:
    return _runtime.setdefault(user_id, {})


def clear_runtime(user_id: int) -> None:
    _runtime.pop(user_id, None)


def build_daily_pack(repo: VocabRepository, user_id: int) -> tuple[list[Word], list[Word]]:
    """(new_words, learned_words) for "words of the day": the first
    NEW_WORDS_PER_DAY words the user hasn't marked learned (lowest id first,
    so unmarked ones are not swapped out for fresh ones) plus up to
    LEARNED_WORDS_PER_DAY random words from those already marked learned.
    Right after a fresh import the learned pool is empty, so the pack is
    just the new words until the user starts marking some."""
    new_pool = repo.get_unlearned_words(user_id, limit=NEW_WORDS_PER_DAY)
    learned_pool = repo.get_random_learned_words(user_id, limit=LEARNED_WORDS_PER_DAY)
    return new_pool, learned_pool


def get_or_create_today_session(repo: VocabRepository, user_id: int) -> Session:
    today = clock.today()
    existing = repo.get_session_by_date(user_id, today)
    if existing:
        return existing
    new_words, learned_words = build_daily_pack(repo, user_id)
    return repo.create_session(
        user_id=user_id,
        d=today,
        new_word_ids=[w.id for w in new_words],
        review_word_ids=[w.id for w in learned_words],  # column name predates the pack redesign
        stage=STAGE_FLASHCARDS,
    )


def get_or_create_active_pack(repo: VocabRepository, user_id: int) -> WordPack:
    """The user's current pack for the 4 study modes (SPEC.md 6.1) - not
    date-keyed like get_or_create_today_session above (that one stays as-is,
    used only by the deprecated "full cycle" mode). Returns the existing
    active pack if there is one, regardless of when it was created; only
    creates a new one when none is active (first ever use, or right after
    the previous pack was explicitly completed via "✅ Пакет вивчено")."""
    existing = repo.get_active_pack(user_id)
    if existing:
        return existing
    new_words, learned_words = build_daily_pack(repo, user_id)
    word_ids = [w.id for w in new_words] + [w.id for w in learned_words]
    return repo.create_pack(user_id, word_ids)


def refit_pack_to_levels(repo: VocabRepository, user_id: int) -> int:
    """After the user changed the levels of words (core/vocab/levels.py):
    the not-yet-learned words of the active pack that are outside the chosen
    levels are swapped for the next words of those levels, right away -
    without waiting for "✅ Пакет вивчено". Learned words of the pack (its
    review half) stay. Returns how many words were swapped (0: pack kept)."""
    pack = repo.get_active_pack(user_id)
    if pack is None or not pack.word_ids:
        return 0
    words = repo.get_words_by_ids(pack.word_ids, user_id)
    fitting = repo.ids_in_chosen_levels(user_id, [w.id for w in words])
    stale = [w.id for w in words if not w.is_learned and w.id not in fitting]
    if not stale:
        return 0
    kept_new = [w.id for w in words if not w.is_learned and w.id in fitting]
    learned = [w.id for w in words if w.is_learned]
    candidates = repo.get_unlearned_words(user_id, limit=NEW_WORDS_PER_DAY + len(pack.word_ids))
    fresh = [w.id for w in candidates if w.id not in pack.word_ids][: max(NEW_WORDS_PER_DAY - len(kept_new), 0)]
    repo.set_pack_words(pack.id, kept_new + fresh + learned)
    clear_runtime(user_id)  # the study modes deal the refitted pack from the start
    return len(stale)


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
