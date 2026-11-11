"""Which tasks a practice round gets.

Every task is shown once: a round takes tasks the user has never answered,
the prepared ones (content/practice/<mode>.json) first. When they run out,
the AI provider makes a batch of new ones of the same type, with prepared
tasks as the quality/format reference and existing ones as "don't repeat";
they are validated with the same rules as the files and stored, so each is
paid for once. Only if the AI fails too does a round reuse the tasks
answered longest ago.

Cost (Claude Haiku 4.5, $1 / $5 per 1M input / output tokens): one batch is
one request of roughly 2-3K input and 1.5-3K output tokens, i.e. about
$0.01-0.02 for GENERATE_BATCH (or BLITZ_GENERATE_BATCH) tasks.
"""

import logging
from typing import Callable

from core.common.ai.provider import AIGenerationError, LLMProvider
from core.practice import content
from core.practice.models import SOURCE_AI, SOURCE_FAKE, SOURCE_PREPARED, PracticeTask
from core.practice.modes import BLITZ
from core.practice.repository import PracticeRepository

logger = logging.getLogger(__name__)

GENERATE_BATCH = 10
BLITZ_GENERATE_BATCH = 25
EXAMPLES_PER_REQUEST = 4
AVOID_PER_REQUEST = 60


def generate(repo: PracticeRepository, provider: LLMProvider, mode: str) -> list[PracticeTask]:
    """One AI request for a batch of new `mode` tasks; stores and returns the
    valid ones ([] if the request failed or nothing was valid)."""
    count = BLITZ_GENERATE_BATCH if mode == BLITZ else GENERATE_BATCH
    examples = repo.sample_payloads(mode, EXAMPLES_PER_REQUEST, source=SOURCE_PREPARED)
    avoid = [content.summary(mode, p) for p in repo.sample_payloads(mode, AVOID_PER_REQUEST)]
    try:
        raw_items = provider.generate_practice_tasks(mode, examples, avoid, count)
    except AIGenerationError:
        logger.warning("Could not generate practice tasks for %s", mode)
        return []
    known = {s.lower() for s in avoid}
    payloads, translations = [], []
    for i, raw in enumerate(raw_items):
        extra = raw.pop("translations", None) if isinstance(raw, dict) else None
        try:
            payload = content.parse_payload(mode, raw, f"AI {mode} #{i + 1}")
        except content.ContentError as e:
            logger.warning("Dropping a generated task: %s", e)
            continue
        line = content.summary(mode, payload).lower()
        if line in known:
            continue
        known.add(line)
        payloads.append(payload)
        translations.append(_clean_translations(extra))
    source = SOURCE_FAKE if getattr(provider, "is_fake", False) else SOURCE_AI
    added = repo.add_generated(mode, payloads, source, translations=translations)
    logger.info("Generated %d new practice tasks for %s", len(added), mode)
    return added


def next_tasks(
    repo: PracticeRepository,
    provider: LLMProvider,
    user_id: int,
    mode: str,
    count: int,
    exclude_ids=(),
    on_generate: Callable[[], None] | None = None,
) -> list[PracticeTask]:
    """Up to `count` tasks of `mode` for a round (fewer only if the mode has
    no tasks at all). `on_generate` is called before an AI request, so the
    user can be told to wait a few seconds."""
    exclude = set(exclude_ids)
    tasks = repo.unseen_tasks(user_id, mode, count, exclude)
    if len(tasks) < count:
        if on_generate:
            on_generate()
        fresh = [t for t in generate(repo, provider, mode) if t.id not in exclude]
        tasks += fresh[: count - len(tasks)]
    if len(tasks) < count:
        exclude |= {t.id for t in tasks}
        tasks += repo.least_recent_tasks(user_id, mode, count - len(tasks), exclude)
    return tasks


def _clean_translations(raw) -> dict:
    """{lang: {field: text}} limited to known languages and translatable fields."""
    from core.common.i18n import DEFAULT_LANGUAGE, LANGUAGES
    from core.practice.repository import TRANSLATABLE_FIELDS

    if not isinstance(raw, dict):
        return {}
    result = {}
    for lang, fields in raw.items():
        if lang in LANGUAGES and lang != DEFAULT_LANGUAGE and isinstance(fields, dict):
            clean = {f: str(v).strip() for f, v in fields.items() if f in TRANSLATABLE_FIELDS and str(v or "").strip()}
            if clean:
                result[lang] = clean
    return result
