"""📝 Письмо (SPEC.md 8.1): the user writes a text, the AI reviews it.

Two kinds of task:
- "📝 Текст на тему": a topic from content/writing/topics.json (one not
  written about yet), 80-150 words, 5 words of the current pack to use;
- "🧱 Текст зі словами пакета": any story with 5-8 words of the current
  pack, 50+ words; the review also says whether each word is used correctly
  in meaning (also reachable from the words menu).

Whether a word is present is checked locally (core/writing/analysis.py, any
form); the AI (one request, ~$0.005-0.008) scores the text on 4 criteria,
lists every error with a fix and a Ukrainian explanation, judges each word's
usage and returns the corrected text. Texts and scores are stored
(`writing_submissions`) for "📈 Мої тексти" and /stats.
"""

from core.common.i18n import t
import logging
import random

from core.common import i18n
from core.common.ai.provider import AIGenerationError
from core.vocab import session as vocab_session
from core.writing import analysis
from core.writing.models import CRITERIA, KIND_PACK, KIND_TOPIC, MAX_PER_CRITERION, WritingReview, WritingTask
from interfaces.telegram import keyboards, menu
from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)

TOPIC_WORDS = 5
PACK_WORDS_MIN, PACK_WORDS_MAX = 5, 8
TOO_SHORT = 20  # fewer words than this is not worth an AI review
TELEGRAM_LIMIT = 4000

_runtime: dict[int, dict] = {}


def _chunks(text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    parts, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            parts.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) + 1 > limit:
            parts.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line
    if current:
        parts.append(current)
    return parts


def review_text(task: WritingTask, text: str, review: WritingReview, word_count: int) -> str:
    lines = [t('📝 Оцінка: {total}/{max_total}', total=review.total, max_total=review.max_total) + (t(' · рівень ≈ {level}', level=review.level) if review.level else "")]
    lines.append("")
    for key, title in ((k, t(v)) for k, v in CRITERIA):
        lines.append(f"• {title}: {review.scores.get(key, 0)}/{MAX_PER_CRITERION}")
    limits = f"{task.min_words}–{task.max_words}" if task.max_words else t('від {min_words}', min_words=task.min_words)
    in_range = word_count >= task.min_words and (task.max_words is None or word_count <= task.max_words)
    lines.append(t('\nОбсяг: {word_count} слів (потрібно {limits}) {v}', word_count=word_count, limits=limits, v='✅' if in_range else '⚠️'))
    if review.word_usage:
        lines.append(t("\nОбов'язкові слова:"))
        for usage in review.word_usage:
            if not usage.used:
                lines.append(t('❌ {word} — не вжито', word=usage.word) + (f": {usage.comment}" if usage.comment else ""))
            elif not usage.correct:
                lines.append(t('⚠️ {word} — вжито неточно', word=usage.word) + (f": {usage.comment}" if usage.comment else ""))
            else:
                lines.append(f"✅ {usage.word}")
    if review.summary:
        lines.append(f"\n💬 {review.summary}")
    return "\n".join(lines)


def errors_text(review: WritingReview) -> str:
    if not review.errors:
        return t('🔍 Помилок не знайдено 🎉')
    lines = [t('🔍 Помилки ({v}):', v=len(review.errors))]
    for n, error in enumerate(review.errors, 1):
        lines.append(f"\n{n}. «{error.fragment}» → «{error.correction}»")
        if error.explanation:
            lines.append(f"   {error.explanation}")
    return "\n".join(lines)


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    repo = ctx.writing_repo
    guarded = require_access(bot)

    def rt() -> dict:
        return _runtime.setdefault(ctx.user.id, {})

    def _show_section(chat_id: int) -> None:
        _runtime.pop(ctx.user.id, None)
        bot.send_message(
            chat_id,
            t("📝 *Письмо*\n\n• *{WRITING_TOPIC_LABEL}* — тема + 5 обов'язкових слів, 80–150 слів.\n• *{WRITING_PACK_LABEL}* — будь-яка розповідь з 5–8 словами пакета.\n\nПісля відправки AI оцінить текст (4 критерії по 5 балів), випише всі помилки з поясненнями й надішле виправлений варіант.", WRITING_TOPIC_LABEL=menu.label(menu.WRITING_TOPIC_LABEL), WRITING_PACK_LABEL=menu.label(menu.WRITING_PACK_LABEL)),
            parse_mode="Markdown",
            reply_markup=menu.keyboard(menu.WRITING_MENU),
        )

    def _pick_words(count_min: int, count_max: int) -> list[tuple[str, str]]:
        """(english, translation) from the current pack, not-yet-learned
        first; topped up with random learned words if the pack is small."""
        pack = vocab_session.get_or_create_active_pack(ctx.vocab_repo, ctx.user.id)
        words = ctx.vocab_repo.get_words_by_ids(pack.word_ids)
        new = [w for w in words if not w.is_learned]
        old = [w for w in words if w.is_learned]
        random.shuffle(new)
        random.shuffle(old)
        chosen = (new + old)[:count_max]
        if len(chosen) < count_min:
            taken = {w.id for w in chosen}
            extra = [w for w in ctx.vocab_repo.get_random_learned_words(ctx.user.id, 20) if w.id not in taken]
            chosen += extra[: count_min - len(chosen)]
        return [(w.english, w.translation) for w in chosen]

    def _start(chat_id: int, kind: str) -> None:
        if kind == KIND_TOPIC:
            topic = repo.pick_topic(ctx.user.id)
            words = _pick_words(TOPIC_WORDS, TOPIC_WORDS)
            native = i18n.pick({"uk": topic["uk"], ctx.lang: topic.get(ctx.lang)}, ctx.lang, "writing topic", topic["en"])
            task = WritingTask(KIND_TOPIC, topic["en"], native, [w for w, _ in words], 80, 150)
            head = t('📝 Текст на тему\n\nТема: {topic_en}\n🇺🇦 {topic_uk}\n\nОбсяг: 80–150 слів.', topic_en=task.topic_en, topic_uk=task.topic_uk)
        else:
            words = _pick_words(PACK_WORDS_MIN, PACK_WORDS_MAX)
            task = WritingTask(
                KIND_PACK, "Write a short story or text on any topic using the given words.",
                t('Розповідь на будь-яку тему з цими словами.'), [w for w, _ in words], 50, None,
            )
            head = t("🧱 Текст зі словами пакета\n\nНапиши зв'язну розповідь на будь-яку тему, від 50 слів.")
        state = rt()
        state.clear()
        state["task"] = task
        lines = [head]
        if words:
            lines.append(t("\nОбов'язково використай ці слова (форму можна змінювати):"))
            lines.extend(f"• {english} — {translation}" for english, translation in words)
        lines.append(t('\nНадішли текст одним повідомленням 👇') + menu.hint())
        markup = keyboards.single_button(t('🔄 Інше завдання'), f"w:new:{kind}")
        bot.send_message(chat_id, "\n".join(lines), reply_markup=markup)
        bot.send_message(chat_id, t('Чекаю на текст ✍️'), reply_markup=menu.keyboard(menu.WRITING_MENU))
        _wait_for_text(chat_id)

    def _wait_for_text(chat_id: int) -> None:
        bot.clear_step_handler_by_chat_id(chat_id)
        bot.register_next_step_handler_by_chat_id(chat_id, _handle_text)

    @guarded
    def _handle_text(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            _runtime.pop(ctx.user.id, None)
            menu.dispatch(nav, message.chat.id)
            return
        state = rt()
        task = state.get("task")
        if task is None:
            return
        chat_id = message.chat.id
        text = (message.text or "").strip()
        word_count = analysis.count_words(text)
        if word_count < TOO_SHORT:
            bot.send_message(
                chat_id,
                t('Це лише {word_count} англ. слів — замало для перевірки. Напиши хоча б {min_words} слів і надішли ще раз.', word_count=word_count, min_words=task.min_words),
            )
            _wait_for_text(chat_id)
            return
        bot.send_message(chat_id, t('⏳ Перевіряю текст, це займе кілька секунд…'))
        try:
            review = ctx.provider.review_writing(text, task, ctx.lang)
        except AIGenerationError:
            bot.send_message(chat_id, t('Не вдалося перевірити текст. Спробуй надіслати його ще раз за хвилину.'))
            _wait_for_text(chat_id)
            return
        for usage in review.word_usage:  # an irregular form the local check missed, or the reverse
            if analysis.is_used(usage.word, text):
                usage.used = True
            if not usage.used:
                usage.correct = False
        ctx.record_activity(chat_id)
        repo.save(ctx.user.id, task.kind, task.topic_en, task.target_words, text, word_count, review)
        _runtime.pop(ctx.user.id, None)
        bot.send_message(chat_id, review_text(task, text, review, word_count))
        for part in _chunks(errors_text(review)):
            bot.send_message(chat_id, part)
        again = keyboards.buttons_row([(t('📝 Ще текст на тему'), "w:new:topic"), (t('🧱 Ще зі словами'), "w:new:pack")])
        corrected = review.corrected_text or text
        parts = _chunks(t('✍️ Виправлений текст:\n\n') + corrected)
        for i, part in enumerate(parts):
            bot.send_message(chat_id, part, reply_markup=again if i == len(parts) - 1 else None)

    def _show_history(chat_id: int) -> None:
        recent = repo.recent(ctx.user.id, 10)
        if not recent:
            bot.send_message(chat_id, t('Ти ще не написав жодного тексту. Почни з «📝 Текст на тему» 👇'),
                             reply_markup=menu.keyboard(menu.WRITING_MENU))
            return
        count, average, best = repo.stats(ctx.user.id)
        lines = [t('📈 Мої тексти: {count}', count=count)]
        if average is not None:
            lines.append(t('Середня оцінка (останні 5): {average:.1f}/20 · найкраща: {best}/20', average=average, best=best))
        lines.append("")
        for s in recent:
            score = f"{s.score_total}/20" if s.score_total is not None else t('без оцінки')
            level = f" · {s.level}" if s.level else ""
            kind = "📝" if s.kind == KIND_TOPIC else "🧱"
            topic = s.topic if s.kind == KIND_TOPIC else t('зі словами пакета')
            lines.append(t('{created_at:%d.%m} {kind} {score}{level} · {word_count} сл. — {topic}', created_at=s.created_at, kind=kind, score=score, level=level, word_count=s.word_count, topic=topic))
        bot.send_message(chat_id, "\n".join(lines), reply_markup=menu.keyboard(menu.WRITING_MENU))

    @bot.callback_query_handler(func=lambda c: c.data.startswith("w:"))
    @guarded
    def handle_writing_callback(call) -> None:
        bot.answer_callback_query(call.id)
        parts = call.data.split(":")
        if parts[1] == "new" and len(parts) > 2 and parts[2] in (KIND_TOPIC, KIND_PACK):
            _start(call.message.chat.id, parts[2])

    @bot.message_handler(commands=["write"])
    @guarded
    def handle_write(message):
        _show_section(message.chat.id)

    return {
        "writing": _show_section,
        menu.WRITING_TOPIC_ACTION: lambda chat_id: _start(chat_id, KIND_TOPIC),
        menu.WRITING_PACK_ACTION: lambda chat_id: _start(chat_id, KIND_PACK),
        menu.WRITING_HISTORY_ACTION: _show_history,
    }
