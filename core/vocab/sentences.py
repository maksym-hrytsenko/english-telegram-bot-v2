"""Sentences for the "fill the blank" study mode (SPEC.md 6.2 #4).

Every word gets 3 prepared sentences, written in advance into JSON files in
content/vocab_sentences/ (see the README there for the format) and loaded
into the `word_sentences` table at startup by `sync_content`.

Which sentence is shown (`next_sentence`, v1.1): every show is counted in the
database (`times_shown`, `last_shown_at`), and the word's least-shown
sentence that this run hasn't used yet is picked (ties: the one shown longest
ago, then the stored order). So a new run no longer starts with the same
first sentence the user already remembers, and a retry inside one run always
gets a different sentence. A new sentence is asked from the AI (and stored,
so it is paid for only once) when this run has used up all stored ones, or
when every stored one has already been shown ROTATE_LIMIT times.
"""

import difflib
import json
import logging
from dataclasses import dataclass
from pathlib import Path

from core.common.ai.provider import AIGenerationError, FillBlankSentence, LLMProvider
from core.common.text_match import CORRECT
from core.vocab.exercises import grade_write_answer
from core.vocab.models import SENTENCE_AI, SENTENCE_FAKE, SENTENCE_PREPARED, Word, WordSentence
from core.vocab.repository import VocabRepository

logger = logging.getLogger(__name__)

CONTENT_DIR = Path(__file__).resolve().parents[2] / "content" / "vocab_sentences"
BLANK = "___"
PREPARED_PER_WORD = 3


class ContentError(ValueError):
    """A sentences file is malformed (message names the file and the word)."""


@dataclass
class PreparedSentence:
    sentence: str
    answer: str
    translation: str


def _parse_item(item, where: str) -> tuple[str, list[PreparedSentence]]:
    if not isinstance(item, dict) or not isinstance(item.get("english"), str) or not item["english"].strip():
        raise ContentError(f'{where}: every item needs a non-empty "english"')
    english = item["english"].strip()
    where = f"{where} [{english}]"
    raw = item.get("sentences")
    if not isinstance(raw, list) or len(raw) != PREPARED_PER_WORD:
        raise ContentError(f'{where}: "sentences" must be a list of exactly {PREPARED_PER_WORD}')
    parsed = []
    for s in raw:
        if not isinstance(s, dict) or not all(isinstance(s.get(k), str) and s[k].strip() for k in ("en", "answer", "uk")):
            raise ContentError(f'{where}: every sentence needs non-empty "en", "answer" and "uk"')
        if s["en"].count(BLANK) != 1:
            raise ContentError(f'{where}: "{s["en"]}" must contain exactly one {BLANK}')
        parsed.append(PreparedSentence(sentence=s["en"].strip(), answer=s["answer"].strip(), translation=s["uk"].strip()))
    return english, parsed


def load_file(path: Path) -> dict[str, list[PreparedSentence]]:
    """english (lowercased) -> its prepared sentences."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ContentError(f"{path.name}: invalid JSON ({e})") from e
    if not isinstance(data, dict) or not isinstance(data.get("words"), list):
        raise ContentError(f'{path.name}: top level must be an object with a "words" list')
    result: dict[str, list[PreparedSentence]] = {}
    for item in data["words"]:
        english, parsed = _parse_item(item, path.name)
        result[english.lower()] = parsed
    return result


def load_all(content_dir: Path = CONTENT_DIR) -> dict[str, list[PreparedSentence]]:
    result: dict[str, list[PreparedSentence]] = {}
    for path in sorted(content_dir.glob("*.json")):
        result.update(load_file(path))
    return result


def sync_content(repo: VocabRepository, content_dir: Path = CONTENT_DIR) -> int:
    """Stores prepared sentences for every word of the shared dictionary that has them in
    the content files but none in the database yet. Returns how many words
    got sentences. A broken file is logged and skipped, it never stops the
    bot (tests/test_vocab_sentences.py validates every shipped file).
    Also drops FakeProvider placeholders left by a run without an API key."""
    repo.delete_sentences_by_source(SENTENCE_FAKE)
    prepared: dict[str, list[PreparedSentence]] = {}
    for path in sorted(content_dir.glob("*.json")):
        try:
            prepared.update(load_file(path))
        except ContentError:
            logger.exception("Skipping broken sentences file %s", path.name)
    if not prepared:
        return 0
    word_ids = repo.get_word_ids_by_english()
    already = repo.word_ids_with_sentences(SENTENCE_PREPARED)
    added = 0
    for english, items in prepared.items():
        word_id = word_ids.get(english)
        if word_id is None or word_id in already:
            continue
        repo.add_prepared_sentences(word_id, [(s.sentence, s.answer, s.translation) for s in items])
        added += 1
    if added:
        logger.info("Loaded prepared fill-blank sentences for %d words", added)
    return added


ROTATE_LIMIT = 2
TOO_SIMILAR = 0.7  # difflib ratio above which a new sentence counts as a near-copy


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


def _generate_distinct(provider: LLMProvider, word: Word, stored: list[WordSentence]) -> FillBlankSentence:
    """A new AI sentence that isn't a near-copy of a stored one: one retry
    if the first is too similar; then the less similar of the two is kept
    (better than nothing). Raises AIGenerationError if the AI fails."""
    avoid = [s.sentence for s in stored]
    best, best_score = None, 2.0
    for _ in range(2):
        candidate = provider.generate_fill_blank_sentence(word.english, word.translation, avoid=avoid)
        score = max((similarity(candidate.sentence, a) for a in avoid), default=0.0)
        if score < best_score:
            best, best_score = candidate, score
        if score <= TOO_SIMILAR:
            break
        avoid = avoid + [candidate.sentence]
    return best


def _least_shown(candidates: list[WordSentence]) -> WordSentence:
    return min(
        candidates,
        key=lambda s: (s.times_shown, s.last_shown_at.isoformat() if s.last_shown_at else "", s.order_index),
    )


def next_sentence(
    repo: VocabRepository, provider: LLMProvider, word: Word, used_ids: set[int] | frozenset = frozenset()
) -> WordSentence | None:
    """The sentence to show for `word` now; `used_ids` - sentences already
    shown to it in this run. Records the show. If the AI fails, falls back
    to a stored sentence (preferably an unused one); None only when the word
    has no sentence at all and the AI failed too."""
    stored = repo.get_sentences(word.id)
    fresh = [s for s in stored if s.id not in used_ids]
    worn_out = bool(stored) and all(s.times_shown >= ROTATE_LIMIT for s in stored)
    if fresh and not worn_out:
        chosen = _least_shown(fresh)
    else:
        try:
            generated = _generate_distinct(provider, word, stored)
        except AIGenerationError:
            logger.warning("Could not generate a fill-blank sentence for %r", word.english)
            if not stored:
                return None
            chosen = _least_shown(fresh or stored)
        else:
            source = SENTENCE_FAKE if getattr(provider, "is_fake", False) else SENTENCE_AI
            chosen = repo.add_sentence(word.id, generated.sentence, generated.answer, generated.translation, source)
            if generated.translations:
                _store_translations(repo, chosen.id, generated)
                chosen = repo.get_sentence(chosen.id)
    repo.mark_sentence_shown(chosen.id)
    return chosen


def save_generated(repo: VocabRepository, provider: LLMProvider, word_id: int, generated: list[FillBlankSentence]) -> None:
    """Stores AI sentences made up front for a newly added word (see
    `generate_fill_blank_sentences`), so the fill-blank mode finds them ready."""
    source = SENTENCE_FAKE if getattr(provider, "is_fake", False) else SENTENCE_AI
    for s in generated:
        stored = repo.add_sentence(word_id, s.sentence, s.answer, s.translation, source)
        _store_translations(repo, stored.id, s)


def _store_translations(repo: VocabRepository, sentence_id: int, generated: FillBlankSentence) -> None:
    """The AI returns a sentence's translation into every language at once."""
    for lang, text in generated.translations.items():
        repo.set_sentence_translation(sentence_id, lang, text)


def check_answer(given: str, word: Word, sentence: WordSentence) -> bool:
    """Accepts both the form in the blank ("went") and the word as stored
    ("go"); spelling must be exact, as in the translate mode."""
    return grade(given, word, sentence)[0] == CORRECT


def grade(given: str, word: Word, sentence: WordSentence) -> tuple[str, str | None]:
    """(CORRECT | NEAR | WRONG, the spelling it was compared with)."""
    return grade_write_answer(given, [sentence.answer, word.english])
