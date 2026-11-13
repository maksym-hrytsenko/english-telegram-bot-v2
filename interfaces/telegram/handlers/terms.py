"""💼 Терміни (SPEC.md 6.5): professional IT terms from the Python course
videos (content/professional_terms/, table `professional_terms`), kept apart
from the main word base.

A session takes SESSION_SIZE terms not learned yet, in course order (all
learned -> a random review set).
- "🃏 Картки термінів": English term (🔊) -> "Показати" -> Ukrainian + context;
  "✅ Знаю" marks the term learned for good (status 'learned'), "🔁 Ще ні"
  brings it back in the next round. Same safeguards as the word cards: only
  the card on screen reacts, an answered card collapses to its front side.
- "✍️ Переклад термінів": Ukrainian term (+ context) -> the user types the
  English one; spelling must be exact (a 1-2 letter slip gets "🟡 Майже!"),
  a wrong answer comes back at the end of the queue. Does not change status.
"""

from core.common.i18n import t
import io
import logging
import random

from core.common import text_match, tts
from core.terms.models import STATUS_LEARNED
from core.terms.repository import TermsRepository
from core.vocab import exercises
from interfaces.telegram import keyboards, menu
from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)

SESSION_SIZE = 10
_runtime: dict[int, dict] = {}


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    repo = TermsRepository(ctx.db)
    guarded = require_access(bot)

    def rt() -> dict:
        return _runtime.setdefault(ctx.user.id, {})

    def _show_section(chat_id: int) -> None:
        _runtime.pop(ctx.user.id, None)
        learned, total = repo.counts()
        bot.send_message(
            chat_id,
            t('💼 Професійні терміни (курс Python)\n\nВивчено: {learned} з {total}\n\n• {TERMS_CARDS_LABEL} — англійський термін → згадай переклад; «✅ Знаю» позначає термін вивченим.\n• {TERMS_TRANSLATE_LABEL} — бачиш український термін, пишеш англійський.\n\nЗа раз — до {SESSION_SIZE} ще не вивчених термінів у порядку курсу.', learned=learned, total=total, TERMS_CARDS_LABEL=menu.label(menu.TERMS_CARDS_LABEL), TERMS_TRANSLATE_LABEL=menu.label(menu.TERMS_TRANSLATE_LABEL), SESSION_SIZE=SESSION_SIZE),
            reply_markup=menu.keyboard(menu.TERMS_MENU),
        )

    def _show_progress(chat_id: int) -> None:
        learned, total = repo.counts()
        terms = repo.get_all()
        recent = [t for t in terms if t.status == STATUS_LEARNED][-10:]
        lines = [t('📋 Вивчено термінів: {learned} з {total} ({v})', learned=learned, total=total, v=keyboards.progress_bar(learned, total))]
        if recent:
            lines.append(t('\nОстанні вивчені:'))
            lines.extend(f"• {term.term_en} — {term.native(ctx.lang)}" for term in recent)
        nxt = repo.study_set(5)
        if learned < total and nxt:
            lines.append(t('\nДалі на черзі:'))
            lines.extend(f"• {t.term_en}" for t in nxt)
        bot.send_message(chat_id, "\n".join(lines), reply_markup=menu.keyboard(menu.TERMS_MENU))

    # --- cards ----------------------------------------------------------

    def _start_cards(chat_id: int) -> None:
        terms = repo.study_set(SESSION_SIZE)
        if not terms:
            bot.send_message(chat_id, t('Термінів поки немає.'))
            return
        ids = [t.id for t in terms]
        random.shuffle(ids)
        state = rt()
        state.clear()
        state.update(mode="cards", round=ids, index=0, retry=[], msg_id=None, learned=0)
        bot.send_message(chat_id, t('🃏 Картки термінів'), reply_markup=menu.keyboard(menu.TERMS_MENU))
        _send_card(chat_id)

    def _current_card() -> int | None:
        state = rt()
        if state.get("mode") != "cards" or state["index"] >= len(state["round"]):
            return None
        return state["round"][state["index"]]

    def _card_markup(term_id: int, revealed: bool):
        buttons = [(t('🔊 Озвучити'), f"t:say:{term_id}")]
        if revealed:
            buttons += [(t('✅ Знаю'), f"t:know:{term_id}"), (t('🔁 Ще ні'), f"t:again:{term_id}")]
        else:
            buttons.append((t('Показати'), f"t:show:{term_id}"))
        return keyboards.buttons_row(buttons)

    def _send_card(chat_id: int) -> None:
        state = rt()
        term = repo.get(state["round"][state["index"]])
        text = f"{keyboards.progress_bar(state['index'] + 1, len(state['round']))}\n\n{term.term_en}"
        sent = bot.send_message(chat_id, text, reply_markup=_card_markup(term.id, revealed=False))
        state["msg_id"] = sent.message_id

    def _reveal(call, term_id: int) -> None:
        if _current_card() != term_id:
            return
        term = repo.get(term_id)
        text = f"{term.term_en} — {term.native(ctx.lang)}"
        if term.context:
            text += f"\n\n💡 {term.context}"
        bot.edit_message_text(
            text, chat_id=call.message.chat.id, message_id=call.message.message_id,
            reply_markup=_card_markup(term_id, revealed=True),
        )

    def _mark(chat_id: int, term_id: int, known: bool) -> None:
        if _current_card() != term_id:
            return  # double tap / an older card
        state = rt()
        ctx.record_activity(chat_id)
        term = repo.get(term_id)
        if known:
            repo.set_status(term_id, STATUS_LEARNED)
            state["learned"] += 1
        else:
            state["retry"].append(term_id)
        try:
            bot.edit_message_text(
                f"{'✅' if known else '🔁'} {term.term_en}", chat_id=chat_id, message_id=state["msg_id"], reply_markup=None
            )
        except Exception:
            logger.debug("Could not collapse a term card", exc_info=True)
        state["index"] += 1
        if state["index"] < len(state["round"]):
            _send_card(chat_id)
            return
        if state["retry"]:
            retry = state["retry"]
            random.shuffle(retry)
            state.update(round=retry, retry=[], index=0)
            bot.send_message(chat_id, t('Коло завершено. Ще раз — терміни, які поки не знаєш: {v}', v=len(retry)))
            _send_card(chat_id)
            return
        learned, total = repo.counts()
        _runtime.pop(ctx.user.id, None)
        bot.send_message(
            chat_id,
            t('🎉 Сесію завершено! Нових вивчених: {v}. Усього вивчено: {learned} з {total}.', v=state['learned'], learned=learned, total=total),
            reply_markup=keyboards.single_button(t('🃏 Наступні терміни'), "t:more"),
        )

    def _say(call, term_id: int) -> None:
        term = repo.get(term_id)
        audio = tts.synthesize_speech(term.term_en) if term else None
        if audio is None:
            bot.send_message(call.message.chat.id, t('Не вдалося згенерувати озвучення, спробуй ще раз.'))
            return
        buffer = io.BytesIO(audio)
        buffer.name = "term.mp3"
        bot.send_audio(call.message.chat.id, buffer, title=term.term_en)

    # --- translate ------------------------------------------------------

    def _start_translate(chat_id: int) -> None:
        terms = repo.study_set(SESSION_SIZE)
        if not terms:
            bot.send_message(chat_id, t('Термінів поки немає.'))
            return
        queue = [t.id for t in terms]
        random.shuffle(queue)
        state = rt()
        state.clear()
        state.update(mode="translate", queue=queue, total=len(queue), mistakes=0)
        bot.send_message(chat_id, t('✍️ Переклад термінів: пиши англійський термін.'), reply_markup=menu.keyboard(menu.TERMS_MENU))
        _ask(chat_id)

    def _ask(chat_id: int) -> None:
        state = rt()
        term = repo.get(state["queue"][0])
        done = state["total"] - len(set(state["queue"]))
        text = f"{keyboards.progress_bar(done + 1, state['total'])}\n\n" + t("🇺🇦 ") + term.native(ctx.lang)
        if term.context:
            text += f"\n💡 {term.context}"
        text += t('\n\nНапиши термін англійською:') + menu.hint()
        sent = bot.send_message(chat_id, text)
        bot.clear_step_handler_by_chat_id(chat_id)
        bot.register_next_step_handler(sent, _handle_answer)

    @guarded
    def _handle_answer(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            _runtime.pop(ctx.user.id, None)
            menu.dispatch(nav, message.chat.id)
            return
        state = rt()
        if state.get("mode") != "translate" or not state.get("queue"):
            return
        chat_id = message.chat.id
        ctx.record_activity(chat_id)
        term = repo.get(state["queue"].pop(0))
        answer = (message.text or "").strip()
        grade, closest = exercises.grade_write_answer(answer, [term.term_en])
        if grade == text_match.CORRECT:
            bot.send_message(chat_id, t('✅ Правильно! {term_en}', term_en=term.term_en))
        else:
            state["mistakes"] += 1
            state["queue"].append(term.id)
            if grade == text_match.NEAR:
                hint = text_match.spelling_hint(answer, term.term_en)
                bot.send_message(chat_id, t('🟡 Майже! Правильно: {term_en}', term_en=term.term_en) + (t('\nНе так: {hint}', hint=hint) if hint else ""))
            else:
                bot.send_message(chat_id, t('❌ Твоя відповідь: {answer}\nПравильно: {term_en}', answer=answer, term_en=term.term_en))
        if state["queue"]:
            _ask(chat_id)
            return
        mistakes = state["mistakes"]
        _runtime.pop(ctx.user.id, None)
        bot.send_message(
            chat_id,
            t('🎉 Переклад термінів завершено!') + (t(' Помилок: {mistakes}', mistakes=mistakes) if mistakes else t(' Без жодної помилки!')),
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("t:"))
    @guarded
    def handle_terms_callback(call) -> None:
        bot.answer_callback_query(call.id)
        parts = call.data.split(":")
        chat_id = call.message.chat.id
        action = parts[1]
        if action == "more":
            _start_cards(chat_id)
            return
        term_id = int(parts[2])
        if action == "show":
            _reveal(call, term_id)
        elif action == "say":
            _say(call, term_id)
        elif action == "know":
            _mark(chat_id, term_id, True)
        elif action == "again":
            _mark(chat_id, term_id, False)

    @bot.message_handler(commands=["terms"])
    @guarded
    def handle_terms(message):
        _show_section(message.chat.id)

    return {
        "terms": _show_section,
        "terms_cards": _start_cards,
        "terms_translate": _start_translate,
        "terms_progress": _show_progress,
    }
