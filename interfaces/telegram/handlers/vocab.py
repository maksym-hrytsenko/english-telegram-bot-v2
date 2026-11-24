from core.common.i18n import t
import logging
import random

from core.common import clock, i18n, text_match
from core.common.ai.provider import WORD_OK, WORD_TYPO, AIGenerationError
from core.vocab import exercises
from core.vocab import sentences as fb_sentences
from core.vocab import session as vocab_session
from core.vocab import study_modes
from core.vocab.study_modes import CARDS_EN_UK, CARDS_UK_EN, FILL_BLANK, FILL_BLANK_CHOICE, FILL_BLANK_WRITE
from core.vocab.models import (
    EXERCISE_MULTIPLE_CHOICE,
    EXERCISE_SENTENCE,
    EXERCISE_WRITE,
    STAGE_FLASHCARDS,
    STAGE_MULTIPLE_CHOICE,
    STAGE_READING,
    STAGE_SENTENCES,
    STAGE_WRITE,
    STAGE_ORDER,
)
from interfaces.telegram import keyboards, menu, speech
from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)


def _word_list_text(words) -> str:
    """`words` is the pack's full 20 (or fewer); "new" vs "learned" for
    display is read live off each word's `learned_at` rather than stored on
    the pack, so a word graduates from "Нові" to "Вивчені" the moment "✅
    Пакет вивчено" fires - without needing a separate snapshot."""
    new_words = [w for w in words if not w.is_learned]
    learned_words = [w for w in words if w.is_learned]
    lines = [t('📚 *Слова на день:* {len} нових + {len2} вивчених\n', len=len(new_words), len2=len(learned_words))]
    if new_words:
        lines.append(t('*Нові:*'))
        lines.extend(f"• {w.english}" for w in new_words)
    if learned_words:
        lines.append(t('\n*Вивчені (для повторення):*'))
        lines.extend(f"• {w.english}" for w in learned_words)
    else:
        lines.append(t("\n_Вивчених слів ще немає — вони з'являться, коли ти позначиш весь пакет вивченим._"))
    lines.append(t('\nОбери режим у меню внизу 👇 Коли опануєш усі слова — тисни «✅ Пакет вивчено».'))
    return "\n".join(lines)


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    repo = ctx.vocab_repo
    provider = ctx.provider
    guarded = require_access(bot)

    def rt() -> dict:
        return vocab_session.get_runtime(ctx.user.id)

    # ------------------------------------------------------------------
    # /today entrypoint
    # ------------------------------------------------------------------

    @bot.message_handler(commands=["today"])
    @guarded
    def handle_today(message):
        _show_today(message.chat.id)

    def _show_today(chat_id: int) -> None:
        """Hub: the current active word pack (SPEC.md 6.1) - the SAME pack,
        every word every time, regardless of date, how many times the bot
        restarted, or how many times a mode was already played through -
        until the user explicitly completes it via "✅ Пакет вивчено" in the
        words menu below (never automatically, never one word at a time)."""
        pack = vocab_session.get_or_create_active_pack(repo, ctx.user.id)
        words = repo.get_words_by_ids(pack.word_ids)
        bot.send_message(chat_id, _word_list_text(words), parse_mode="Markdown")
        _show_words_menu(chat_id)

    def _confirm_pack_learned(chat_id: int) -> None:
        """"✅ Пакет вивчено" can't be undone (the words move to the learned
        pool and a new pack is built), so it is asked first."""
        pack = repo.get_active_pack(ctx.user.id)
        if pack is None or not pack.word_ids:
            bot.send_message(chat_id, t('У пакеті ще немає слів.'))
            return
        bot.send_message(
            chat_id,
            t('Ви впевнені, що вивчили цей пакет ({len} слів)? Слова перейдуть до вивчених, і ти отримаєш новий пакет.', len=len(pack.word_ids)),
            reply_markup=keyboards.buttons_row([(t('✅ Так'), "v:pack:yes"), (t('❌ Ні'), "v:pack:no")]),
        )

    def _mark_pack_learned(chat_id: int) -> None:
        """"✅ Пакет вивчено" (words menu) - the ONLY way any word's
        `learned_at` gets set (SPEC.md 6.1): transfers the whole current pack
        at once, never per-word from inside a study mode. Completes the pack
        and immediately shows the hub again, which lazily builds the next one."""
        pack = repo.get_active_pack(ctx.user.id)
        if pack is None or not pack.word_ids:
            bot.send_message(chat_id, t('У пакеті ще немає слів.'))
            return
        repo.mark_words_learned(pack.word_ids)
        repo.complete_pack(pack.id, clock.now())
        vocab_session.clear_runtime(ctx.user.id)
        bot.send_message(chat_id, t('🎉 Пакет позначено вивченим! Ось новий пакет:'))
        _show_today(chat_id)

    def _show_words_menu(chat_id: int) -> None:
        """Back from a mode's variant menu to the list of study modes."""
        bot.send_message(chat_id, t('Обери режим вивчення:'), reply_markup=menu.keyboard(menu.WORDS_MENU))

    # ------------------------------------------------------------------
    # study modes. `_mode_starters` maps (mode key, variant key or None) ->
    # runner. Everything in core/vocab/study_modes.py that has no runner here
    # answers "in development"; a mode with variants first swaps the bottom
    # menu for its own one, with a button per variant.
    # ------------------------------------------------------------------

    def _start_mode(chat_id: int, key: str, variant_key: str | None = None) -> None:
        starter = _mode_starters.get((key, variant_key))
        if starter is not None:
            starter(chat_id)
            return

        mode = study_modes.get_mode(key)
        if mode is None:
            bot.send_message(chat_id, t('Невідомий режим.'))
            return

        if variant_key is None and mode.variants:
            lines = [f"*{menu.label(mode.label)}* — {t(mode.description)}\n", t('Обери варіант у меню внизу:')]
            lines.extend(f"• {menu.label(v.title)} — {t(v.description)}" for v in mode.variants)
            bot.send_message(
                chat_id,
                "\n".join(lines),
                parse_mode="Markdown",
                reply_markup=menu.keyboard(menu.variants_menu(mode.key)),
            )
            return

        variant = mode.get_variant(variant_key) if variant_key else None
        if variant_key and variant is None:
            bot.send_message(chat_id, t('Невідомий варіант режиму.'))
            return
        name = f"{menu.label(mode.label)} — {menu.label(variant.title)}" if variant else menu.label(mode.label)
        bot.send_message(chat_id, t('🚧 Режим «{name}» ще в розробці.', name=name))

    def _start_full_cycle(chat_id: int) -> None:
        session = vocab_session.get_or_create_today_session(repo, ctx.user.id)
        if session.completed_at is not None:
            bot.send_message(
                chat_id,
                t('Сьогоднішню сесію вже пройдено ✅\nХочеш вільно повторити ці слова (без впливу на прогрес)?'),
                reply_markup=keyboards.single_button(t('Повторити'), "v:repeat"),
            )
            return

        state = rt()
        state.clear()
        state["session"] = session
        state["words"] = repo.get_words_by_ids(session.all_word_ids)
        state["results"] = {}
        state["practice_mode"] = False
        state["mc_options"] = {}
        _start_stage(chat_id, session.stage)

    # ------------------------------------------------------------------
    # study mode 1: cards (SPEC.md 6.2 #1)
    #
    # Round 1 is the WHOLE current pack, every time this mode is (re)started
    # - no per-word memory carries over between runs, and nothing here ever
    # touches `words.learned_at` (SPEC.md 6.1: only "✅ Пакет вивчено" does,
    # for the whole pack at once). "✅ Вивчив" / "🔁 Ще ні" are purely local
    # to this one run: "вивчив" just means "don't show me this card again
    # THIS round", "ще ні" queues it for the next round. Restarting cards
    # from the words menu forgets all of that and deals the full pack again.
    # ------------------------------------------------------------------

    #
    # Robustness rules (all from real use):
    # - only the card currently on screen reacts to "Показати" / "Вивчив" /
    #   "Ще ні": a double tap, or a tap on an older card, used to advance
    #   the round past a word that was never answered;
    # - an answered card collapses to "✅ front" / "🔁 front" (no other
    #   side), so scrolling up never shows answers;
    # - the most recently answered card - and only that one - keeps a
    #   "↩️" button that flips its answer, in case of a mis-tap;
    # - "Ще коло" deletes the previous round's cards from the chat.
    # ------------------------------------------------------------------

    CARDS_MODE = "cards"
    CARD_HIDDEN_TEXT = '🃏 картку приховано'

    def _card_sides(word, direction: str) -> tuple[str, str]:
        return (word.english, word.translation) if direction == CARDS_EN_UK else (word.translation, word.english)

    def _cards_state() -> dict | None:
        state = rt()
        return state if state.get("mode") == CARDS_MODE else None

    def _start_cards(chat_id: int, direction: str) -> None:
        pack = vocab_session.get_or_create_active_pack(repo, ctx.user.id)
        if not pack.word_ids:
            bot.send_message(chat_id, t('У пакеті ще немає слів.'))
            return
        word_ids = list(pack.word_ids)
        random.shuffle(word_ids)
        state = rt()
        state.clear()
        state.update(
            mode=CARDS_MODE,
            direction=direction,
            round_word_ids=word_ids,
            retry_ids=[],
            index=0,
            phase="card",  # "card" while a card waits for an answer, "summary" between rounds
            card_msg_ids=[],  # cards of the current round, deleted when the next one starts
            current_msg_id=None,
            last_answer=None,  # {"word_id", "learned", "msg_id"} - the one card "↩️" can flip
        )
        _send_card(chat_id)

    def _current_card_id() -> int | None:
        state = _cards_state()
        if state is None or state["phase"] != "card":
            return None
        return state["round_word_ids"][state["index"]]

    def _send_card(chat_id: int) -> None:
        state = rt()
        word_ids = state["round_word_ids"]
        index = state["index"]
        word = repo.get_word(word_ids[index])
        front, _ = _card_sides(word, state["direction"])
        text = f"{keyboards.progress_bar(index + 1, len(word_ids))}\n\n*{front}*"
        show_audio = state["direction"] == CARDS_EN_UK
        sent = bot.send_message(
            chat_id, text, parse_mode="Markdown",
            reply_markup=keyboards.cards_keyboard(word.id, revealed=False, show_audio=show_audio),
        )
        state["current_msg_id"] = sent.message_id
        state["card_msg_ids"].append(sent.message_id)

    def _reveal_card(call, word_id: int) -> None:
        if _current_card_id() != word_id:
            return  # an old card: revealing it would only leak an answer
        state = rt()
        word = repo.get_word(word_id)
        front, back = _card_sides(word, state["direction"])
        text = f"*{front}* — _{back}_"
        if word.example:
            text += f"\n\n{word.example}"
        bot.edit_message_text(
            text,
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            parse_mode="Markdown",
            reply_markup=keyboards.cards_keyboard(word.id, revealed=True, show_audio=True, has_note=bool(word.usage_note)),
        )

    def _send_usage_note(chat_id: int, word_id: int) -> None:
        word = repo.get_word(word_id)
        if word is None or not word.usage_note:
            return
        bot.send_message(chat_id, f"💡 {word.english} — {word.translation}\n\n{word.usage_note}")

    def _note_word_id(words) -> int | None:
        """The first of `words` that has a usage note (for "💡 Різниця")."""
        return next((w.id for w in words if w and w.usage_note), None)

    def _say_card(call, word_id: int) -> None:
        word = repo.get_word(word_id)
        if word is not None:
            _send_word_audio(call.message.chat.id, word)

    def _collapse_card(chat_id: int, msg_id: int, word_id: int, learned: bool, undoable: bool) -> None:
        """Answered card -> just its mark and front side; the "↩️" button
        only while it is the last answered card."""
        state = rt()
        front, _ = _card_sides(repo.get_word(word_id), state["direction"])
        mark = "✅" if learned else "🔁"
        try:
            bot.edit_message_text(
                f"{mark} {front}",
                chat_id=chat_id,
                message_id=msg_id,
                reply_markup=keyboards.cards_undo_keyboard(word_id, learned) if undoable else None,
            )
        except Exception:  # message too old / already gone - nothing to collapse
            logger.debug("Could not collapse card message %s", msg_id, exc_info=True)

    def _mark_card(chat_id: int, word_id: int, learned: bool) -> None:
        if _current_card_id() != word_id:
            return  # double tap or a tap on an older card: never advance twice
        ctx.record_activity(chat_id)
        state = rt()
        if not learned:
            state["retry_ids"].append(word_id)  # "ще ні" - back in the next round
        previous = state["last_answer"]
        if previous is not None:
            _collapse_card(chat_id, previous["msg_id"], previous["word_id"], previous["learned"], undoable=False)
        msg_id = state["current_msg_id"]
        state["last_answer"] = {"word_id": word_id, "learned": learned, "msg_id": msg_id}
        _collapse_card(chat_id, msg_id, word_id, learned, undoable=True)
        index = state["index"]
        word_ids = state["round_word_ids"]
        if index + 1 < len(word_ids):
            state["index"] = index + 1
            _send_card(chat_id)
        else:
            _finish_round(chat_id)

    def _undo_card(chat_id: int, word_id: int) -> None:
        """"↩️" on the last answered card: flips "вивчив" <-> "ще ні". Works
        both mid-round and right after the round's summary (then the summary
        is re-sent with the corrected count)."""
        state = _cards_state()
        last = state.get("last_answer") if state else None
        if last is None or last["word_id"] != word_id:
            bot.send_message(chat_id, t('Змінити можна лише останню відповідь.'))
            return
        learned = not last["learned"]
        last["learned"] = learned
        target = state["retry_ids"] if state["phase"] == "card" else state["next_ids"]
        if learned:
            if word_id in target:
                target.remove(word_id)
        elif word_id not in target:
            target.append(word_id)
        _collapse_card(chat_id, last["msg_id"], word_id, learned, undoable=True)
        if state["phase"] == "summary":
            _send_round_summary(chat_id, corrected=True)

    def _finish_round(chat_id: int) -> None:
        state = rt()
        remaining_ids = state["retry_ids"]
        random.shuffle(remaining_ids)
        state["next_ids"] = remaining_ids
        state["retry_ids"] = []
        state["phase"] = "summary"
        state["current_msg_id"] = None
        _send_round_summary(chat_id)

    def _send_round_summary(chat_id: int, corrected: bool = False) -> None:
        state = rt()
        remaining = len(state["next_ids"])
        prefix = t('Виправлено ↩️\n') if corrected else ""
        if not remaining:
            bot.send_message(chat_id, prefix + t('🎉 Пройдено всі слова цього кола карток!'))
            return
        total = len(state["round_word_ids"])
        text = t('{prefix}Коло завершено ✅\nЛишилось повторити: {remaining} з {total}', prefix=prefix, remaining=remaining, total=total)
        bot.send_message(chat_id, text, reply_markup=keyboards.cards_round_summary_keyboard(has_remaining=True))

    def _hide_round_cards(chat_id: int) -> None:
        """Removes the finished round's cards, so the next round can't be
        answered by scrolling up. Telegram refuses to delete messages older
        than 48h - those get blanked instead."""
        state = rt()
        for msg_id in state["card_msg_ids"]:
            try:
                bot.delete_message(chat_id, msg_id)
            except Exception:
                try:
                    bot.edit_message_text(t(CARD_HIDDEN_TEXT), chat_id=chat_id, message_id=msg_id, reply_markup=None)
                except Exception:
                    logger.debug("Could not hide card message %s", msg_id, exc_info=True)
        state["card_msg_ids"] = []

    def _restart_cards_round(chat_id: int) -> None:
        state = _cards_state()
        if state is None or state["phase"] != "summary" or not state["next_ids"]:
            bot.send_message(chat_id, t('Це коло вже неактуальне.'))
            return
        _hide_round_cards(chat_id)
        state.update(
            round_word_ids=state.pop("next_ids"),
            index=0,
            phase="card",
            last_answer=None,
        )
        _send_card(chat_id)

    def _finish_cards(chat_id: int) -> None:
        vocab_session.clear_runtime(ctx.user.id)
        bot.send_message(chat_id, t('Гарна робота! 👍'))

    # ------------------------------------------------------------------
    # study mode 2: match pairs (SPEC.md 6.2 #2)
    #
    # The WHOLE pack, shuffled, dealt in rounds of MATCH_ROUND_SIZE; a short
    # last round is topped up with random learned words (then any words) so
    # it still has something to choose between. One message per round: a
    # grid of buttons, English on the left, the translations shuffled on the
    # right; the user taps one in each column (either order). A right pair
    # turns ✅ and stops reacting, a wrong one flashes ❌ in the text and
    # counts a mistake. Callback data carries only slot numbers. Nothing is
    # written to the DB (SPEC.md 6.1).
    # ------------------------------------------------------------------

    MATCH_MODE = study_modes.MATCH
    MATCH_ROUND_SIZE = 5
    MATCH_TITLE = "🔗 Пари — з'єднай слово з перекладом"

    def _start_match(chat_id: int) -> None:
        pack = vocab_session.get_or_create_active_pack(repo, ctx.user.id)
        if not pack.word_ids:
            bot.send_message(chat_id, t('У пакеті ще немає слів.'))
            return
        queue = list(pack.word_ids)
        random.shuffle(queue)
        rounds = [queue[i : i + MATCH_ROUND_SIZE] for i in range(0, len(queue), MATCH_ROUND_SIZE)]
        state = rt()
        state.clear()
        state.update(mode=MATCH_MODE, rounds=rounds, round_no=0, total_mistakes=0, words_done=0)
        _deal_match_round(chat_id)

    def _top_up_round(word_ids: list[int]) -> list[int]:
        """A short round gets random learned words (else any words) added,
        so there is still a real choice to make."""
        missing = MATCH_ROUND_SIZE - len(word_ids)
        if missing <= 0:
            return word_ids
        taken = set(word_ids)
        translations = {repo.get_word(i).translation.lower() for i in word_ids}
        extra = []
        for pool in (repo.get_random_learned_words(ctx.user.id, 20), repo.get_random_words(ctx.user.id, 20)):
            for w in pool:
                if len(extra) == missing:
                    break
                if w.id not in taken and w.translation.lower() not in translations:
                    extra.append(w.id)
                    taken.add(w.id)
                    translations.add(w.translation.lower())
        return word_ids + extra

    def _deal_match_round(chat_id: int) -> None:
        state = rt()
        own = state["rounds"][state["round_no"]]
        word_ids = _top_up_round(list(own))
        random.shuffle(word_ids)
        right = list(range(len(word_ids)))
        random.shuffle(right)
        state.update(
            words=word_ids,
            own_count=len(own),
            right=right,  # right[j] = index (into words) of the translation in right slot j
            done_left=set(),  # indexes into words whose English button is matched
            done_right=set(),  # indexes into words whose translation button is matched
            sel_left=None,
            sel_right=None,
            mistakes=0,
        )
        sent = bot.send_message(chat_id, _match_text(), reply_markup=_match_markup())
        state["msg_id"] = sent.message_id

    def _match_text(note: str = "") -> str:
        state = rt()
        rounds = len(state["rounds"])
        text = t('{TITLE}\nРаунд {state} з {rounds}', TITLE=t(MATCH_TITLE), state=state['round_no'] + 1, rounds=rounds)
        if state["mistakes"]:
            text += t(' · помилок: {state}', state=state['mistakes'])
        return text + (f"\n\n{note}" if note else "")

    def _match_markup():
        state = rt()
        words = [repo.get_word(i) for i in state["words"]]
        cells = []
        for row in range(len(words)):
            left_word = words[row]
            if row in state["done_left"]:
                left = (f"✅ {left_word.english}", "v:mt:x")
            else:
                mark = "👉 " if state["sel_left"] == row else ""
                left = (f"{mark}{left_word.english}", f"v:mt:l:{row}")
            idx = state["right"][row]
            if idx in state["done_right"]:
                right = (f"✅ {words[idx].translation}", "v:mt:x")
            else:
                mark = "👉 " if state["sel_right"] == row else ""
                right = (f"{mark}{words[idx].translation}", f"v:mt:r:{row}")
            cells.append((left, right))
        return keyboards.match_keyboard(cells)

    def _match_pick(call, side: str, slot: int) -> None:
        state = rt()
        if state.get("mode") != MATCH_MODE or "words" not in state or slot >= len(state["words"]):
            return
        if (side == "l" and slot in state["done_left"]) or (side == "r" and state["right"][slot] in state["done_right"]):
            return
        state["sel_left" if side == "l" else "sel_right"] = slot
        if state["sel_left"] is None or state["sel_right"] is None:
            _edit_match(call.message.chat.id, _match_text())
            return
        words = [repo.get_word(i) for i in state["words"]]
        li, ri = state["sel_left"], state["right"][state["sel_right"]]
        ctx.record_activity(call.message.chat.id)
        left_word, right_word = words[li], words[ri]
        state["sel_left"] = state["sel_right"] = None
        if left_word.translation.strip().lower() == right_word.translation.strip().lower():
            # same translation = a right pair, even if it's the other synonym's slot
            state["done_left"].add(li)
            state["done_right"].add(ri)
            if len(state["done_left"]) >= len(words):
                _finish_match_round(call.message.chat.id)
                return
            _edit_match(call.message.chat.id, _match_text(f"✅ {left_word.english} — {left_word.translation}"))
        else:
            state["mistakes"] += 1
            _edit_match(call.message.chat.id, _match_text(f"❌ {left_word.english} ≠ {right_word.translation}"))

    def _edit_match(chat_id: int, text: str, with_buttons: bool = True) -> None:
        try:
            bot.edit_message_text(
                text, chat_id=chat_id, message_id=rt()["msg_id"],
                reply_markup=_match_markup() if with_buttons else None,
            )
        except Exception:  # "message is not modified" etc.
            logger.debug("Could not update the match message", exc_info=True)

    def _finish_match_round(chat_id: int) -> None:
        state = rt()
        state["total_mistakes"] += state["mistakes"]
        state["words_done"] += state["own_count"]
        lines = [t('{TITLE}\nРаунд {state} з {len} — усі пари знайдено ✅', TITLE=t(MATCH_TITLE), state=state['round_no'] + 1, len=len(state['rounds']))]
        lines.extend(f"{repo.get_word(i).english} — {repo.get_word(i).translation}" for i in state["words"])
        _edit_match(chat_id, "\n".join(lines), with_buttons=False)
        has_next = state["round_no"] + 1 < len(state["rounds"])
        result = t('Помилок у раунді: {state}', state=state['mistakes']) if state["mistakes"] else t('Без жодної помилки! 🎯')
        if has_next:
            bot.send_message(
                chat_id,
                result,
                reply_markup=keyboards.buttons_row([(t('Наступний раунд'), "v:mt:next"), (t('Завершити'), "v:mt:done")]),
            )
        else:
            _match_summary(chat_id, prefix=result + "\n\n")

    def _next_match_round(chat_id: int) -> None:
        state = rt()
        if state.get("mode") != MATCH_MODE or state["round_no"] + 1 >= len(state["rounds"]):
            bot.send_message(chat_id, t('Ця вправа вже завершена.'))
            return
        if len(state["done_left"]) < len(state["words"]):
            return  # the current round is still going (a stray old button)
        state["round_no"] += 1
        _deal_match_round(chat_id)

    def _match_summary(chat_id: int, prefix: str = "") -> None:
        state = rt()
        if state.get("mode") != MATCH_MODE:
            bot.send_message(chat_id, t('Ця вправа вже завершена.'))
            return
        total = state["total_mistakes"]
        text = (
            t('{prefix}🔗 Пари завершено! Слів пакета пройдено: {state}\n', prefix=prefix, state=state['words_done'])
            + (t('Помилок усього: {total}', total=total) if total else t('Без жодної помилки!'))
        )
        vocab_session.clear_runtime(ctx.user.id)
        bot.send_message(chat_id, text)

    # ------------------------------------------------------------------
    # study mode 3: translate uk -> en (SPEC.md 6.2 #3)
    #
    # `queue` starts as the WHOLE pack shuffled, every time this mode is
    # (re)started - no per-word memory carries over between runs, and
    # nothing here touches `words.learned_at` (SPEC.md 6.1: only "✅ Пакет
    # вивчено" does, for the whole pack at once). A correct answer just
    # drops the word for the rest of THIS run (never asked again this
    # session), a wrong one pushes it to the back of the queue (asked again
    # later, still this session). Progress is measured by distinct words
    # still in the queue, since a wrong word can be in there more than
    # once-worth of "turns" without inflating the total.
    #
    # Autocorrection: the Telegram Bot API has no way to turn off the
    # client-side keyboard's autocorrect/predictive text for a chat - a bot
    # only ever receives the final text, after the OS keyboard has already
    # "fixed" it. So this can't be switched off from the bot's side; the
    # mitigations below are what's actually possible instead.
    # ------------------------------------------------------------------

    def _start_translate(chat_id: int) -> None:
        pack = vocab_session.get_or_create_active_pack(repo, ctx.user.id)
        if not pack.word_ids:
            bot.send_message(chat_id, t('У пакеті ще немає слів.'))
            return
        queue = list(pack.word_ids)
        random.shuffle(queue)
        state = rt()
        state.clear()
        state["mode"] = "translate"
        state["queue"] = queue
        state["total"] = len(queue)
        state["mistakes"] = 0
        bot.send_message(
            chat_id,
            t('✍️ Переклад укр → англ\n\nПорада: клавіатура телефона любить автовиправляти англійські слова. Якщо відповідь через це зарахують неправильно — під нею буде кнопка «це автокорекція», яка перезарахує її на правильну. Вимкнути автовиправлення самому можна в налаштуваннях клавіатури телефона.'),
        )
        _ask_translate_word(chat_id)

    def _ask_translate_word(chat_id: int) -> None:
        state = rt()
        word = repo.get_word(state["queue"][0])
        done = state["total"] - len(set(state["queue"]))
        text = (
            t('{bar}\n\n🇺🇦 *{translation}*\n\nНапиши переклад англійською:', bar=keyboards.progress_bar(done + 1, state['total']), translation=word.translation) + menu.hint()
        )
        sent = bot.send_message(chat_id, text, parse_mode="Markdown")
        bot.register_next_step_handler(sent, _handle_translate_answer)

    @guarded
    def _handle_translate_answer(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            vocab_session.clear_runtime(ctx.user.id)
            menu.dispatch(nav, message.chat.id)
            return
        state = rt()
        if state.get("mode") != "translate" or not state.get("queue"):
            return  # stray answer left over from an already-finished/abandoned session
        chat_id = message.chat.id
        word_id = state["queue"].pop(0)
        word = repo.get_word(word_id)
        candidates = repo.get_words_by_translation(ctx.user.id, word.translation) or [word]
        answer = (message.text or "").strip()
        ctx.record_activity(chat_id)
        grade, closest = exercises.grade_write_answer(answer, [c.english for c in candidates])
        if grade == text_match.CORRECT:
            bot.send_message(chat_id, t('✅ Правильно! Твоя відповідь: {answer}', answer=answer))
        else:
            state["mistakes"] += 1
            state["queue"].append(word_id)  # ask again later in this session
            right_answers = ", ".join(sorted({c.english for c in candidates}))
            bot.send_message(
                chat_id,
                _wrong_answer_text(answer, grade, closest, right_answers),
                reply_markup=keyboards.answer_feedback_keyboard(f"v:tr:ok:{word_id}", _note_word_id(candidates)),
            )
        if state["queue"]:
            _ask_translate_word(chat_id)
        else:
            _finish_translate(chat_id)

    def _wrong_answer_text(
        answer: str, grade: str, closest: str | None, right_answers: str, retry_note: bool = True
    ) -> str:
        """Plain text (no Markdown: answers may contain _ or *). A near miss
        is still a mistake, but says which letters are off."""
        if grade == text_match.NEAR and closest:
            hint = text_match.spelling_hint(answer, closest)
            return (
                t('🟡 Майже! Твоя відповідь: {answer}\nПравильно: {answers}', answer=answer, answers=right_answers)
                + (t('\nНе так: {hint}', hint=hint) if hint else "")
                + (t('\nПравопис теж рахується, тож слово ще повернеться.') if retry_note else "")
            )
        return t('❌ Твоя відповідь: {answer}\nПравильно: {answers}', answer=answer, answers=right_answers)

    def _accept_autocorrect(chat_id: int, word_id: int) -> None:
        """"✏️ Це автокорекція — зарахувати" on a wrong-answer message. The
        session has already moved on to the next word (or finished) by the
        time this can be tapped, so this only fixes the bookkeeping - it
        must not re-send a question or it would duplicate the live prompt."""
        state = rt()
        if state.get("mode") != "translate" or word_id not in state.get("queue", []):
            bot.send_message(chat_id, t('Це слово вже опрацьоване.'))
            return
        state["queue"].remove(word_id)
        state["mistakes"] = max(0, state["mistakes"] - 1)
        bot.send_message(chat_id, t('Зараховано ✅ Більше не питатиму це слово в цій сесії.'))

    def _finish_translate(chat_id: int) -> None:
        mistakes = rt().get("mistakes", 0)
        vocab_session.clear_runtime(ctx.user.id)
        text = t('🎉 Переклад завершено!') + (t('\nПомилок: {mistakes}', mistakes=mistakes) if mistakes else t(' Без жодної помилки!'))
        bot.send_message(chat_id, text)

    # ------------------------------------------------------------------
    # study mode 4: fill the blank (SPEC.md 6.2 #4)
    #
    # `queue` starts as the WHOLE pack, shuffled, every time this mode is
    # (re)started - no per-word memory carries over between runs, and
    # nothing here touches `words.learned_at` (SPEC.md 6.1: only "✅ Пакет
    # вивчено" does, for the whole pack at once). A correct answer just
    # drops the word for the rest of THIS run; a wrong one (or "не знаю")
    # re-inserts it FB_REQUEUE_GAP words later. The sentence comes from
    # core/vocab/sentences.next_sentence: the least-shown one this run hasn't
    # used, so a retry never repeats a sentence and a new run doesn't start
    # with the same one; the AI makes more when they run out. Sentences go out as plain text:
    # "___" would open italics in Telegram Markdown.
    # ------------------------------------------------------------------

    FB_REQUEUE_GAP = 3

    def _start_fill_blank(chat_id: int, variant: str) -> None:
        pack = vocab_session.get_or_create_active_pack(repo, ctx.user.id)
        if not pack.word_ids:
            bot.send_message(chat_id, t('У пакеті ще немає слів.'))
            return
        queue = list(pack.word_ids)
        random.shuffle(queue)
        state = rt()
        state.clear()
        state.update(
            mode=FILL_BLANK,
            variant=variant,
            pack_word_ids=list(pack.word_ids),
            queue=queue,
            total=len(queue),
            attempts={},
            used_sentences={},  # word_id -> sentence ids shown in this run
            mistakes=0,
            repeated=[],
            no_sentence=[],
            current=None,
        )
        intro = t('🧩 Речення з пропуском\n\nВстав пропущене слово. Якщо в реченні є інші незнайомі слова — тисни «🇺🇦 Переклад речення».')
        if variant == FILL_BLANK_WRITE:
            intro += t('\n\nПорада: якщо клавіатура автовиправить слово й відповідь не зарахують — під нею буде кнопка «це автокорекція».')
        bot.send_message(chat_id, intro)
        _ask_fill_blank(chat_id)

    def _fill_blank_options(word, sentence) -> list[str]:
        """The right answer + 2 other words of the pack (random words of the
        whole base when the pack is too small), shuffled."""
        state = rt()
        taken = {sentence.answer.lower(), word.english.lower()}
        pool = [w.english for w in repo.get_words_by_ids(state["pack_word_ids"]) if w.id != word.id]
        random.shuffle(pool)
        if len(pool) < 2:
            pool += [w.english for w in repo.get_random_words(ctx.user.id, 10)]
        distractors = []
        for english in pool:
            if english.lower() not in taken:
                distractors.append(english)
                taken.add(english.lower())
            if len(distractors) == 2:
                break
        # A blank at the start of the sentence has a capitalised answer
        # ("Both"); capitalise the distractors too, or the case gives it away.
        if sentence.answer[:1].isupper():
            distractors = [d[:1].upper() + d[1:] for d in distractors]
        options = distractors + [sentence.answer]
        random.shuffle(options)
        return options

    def _ask_fill_blank(chat_id: int) -> None:
        state = rt()
        while state["queue"]:
            word = repo.get_word(state["queue"][0])
            used = state["used_sentences"].setdefault(word.id, set())
            sentence = fb_sentences.next_sentence(repo, provider, word, used)
            if sentence is not None:
                used.add(sentence.id)
                break
            state["queue"].pop(0)
            state["no_sentence"].append(word.english)
        else:
            _finish_fill_blank(chat_id)
            return

        options = _fill_blank_options(word, sentence) if state["variant"] == FILL_BLANK_CHOICE else None
        state["current"] = {"word_id": word.id, "sentence_id": sentence.id, "options": options}
        done = state["total"] - len(set(state["queue"]))
        prompt = t('Обери пропущене слово:') if options else t('Напиши пропущене слово:') + menu.hint()
        text = f"{keyboards.progress_bar(done + 1, state['total'])}\n\n{sentence.sentence}\n\n{prompt}"
        sent = bot.send_message(
            chat_id,
            text,
            reply_markup=keyboards.fill_blank_keyboard(word.id, sentence.id, options, show_translation=True),
        )
        if state["variant"] == FILL_BLANK_WRITE:
            bot.clear_step_handler_by_chat_id(chat_id)  # never two live answer handlers
            bot.register_next_step_handler(sent, _handle_fill_blank_text)

    def _fill_blank_current(word_id: int) -> dict | None:
        state = rt()
        current = state.get("current") if state.get("mode") == FILL_BLANK else None
        if current is None or current["word_id"] != word_id:
            return None
        return current

    @guarded
    def _handle_fill_blank_text(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            vocab_session.clear_runtime(ctx.user.id)
            menu.dispatch(nav, message.chat.id)
            return
        state = rt()
        if state.get("mode") != FILL_BLANK or state.get("current") is None:
            return  # stray answer left over from an already-finished/abandoned run
        _grade_fill_blank(message.chat.id, (message.text or "").strip(), is_skip=False)

    def _pick_fill_blank_option(chat_id: int, word_id: int, index: int) -> None:
        current = _fill_blank_current(word_id)
        if current is None or not current["options"] or index >= len(current["options"]):
            bot.send_message(chat_id, t('Це питання вже неактуальне.'))
            return
        _grade_fill_blank(chat_id, current["options"][index], is_skip=False)

    def _skip_fill_blank(chat_id: int, word_id: int) -> None:
        if _fill_blank_current(word_id) is None:
            bot.send_message(chat_id, t('Це питання вже неактуальне.'))
            return
        _grade_fill_blank(chat_id, "", is_skip=True)

    def _grade_fill_blank(chat_id: int, answer: str, is_skip: bool) -> None:
        state = rt()
        current = state["current"]
        state["current"] = None
        word_id = state["queue"].pop(0)
        word = repo.get_word(word_id)
        sentence = repo.get_sentence(current["sentence_id"])
        full = sentence.sentence.replace(fb_sentences.BLANK, sentence.answer.upper())
        grade, closest = (text_match.WRONG, None) if is_skip else fb_sentences.grade(answer, word, sentence)
        ctx.record_activity(chat_id)
        if grade == text_match.CORRECT:
            bot.send_message(chat_id, t('✅ Правильно! Твоя відповідь: {answer}\n\n{full}', answer=answer, full=full))
        else:
            state["mistakes"] += 1
            state["attempts"][word_id] = state["attempts"].get(word_id, 0) + 1
            if word.english not in state["repeated"]:
                state["repeated"].append(word.english)
            state["queue"].insert(min(FB_REQUEUE_GAP, len(state["queue"])), word_id)
            if is_skip:
                head = t('🤷 Нічого страшного.\nПравильно: {answer}', answer=sentence.answer)
            else:
                head = _wrong_answer_text(answer, grade, closest, sentence.answer, retry_note=False)
            autocorrect = f"v:fb:ok:{word_id}" if not is_skip and state["variant"] == FILL_BLANK_WRITE else None
            markup = keyboards.answer_feedback_keyboard(autocorrect, _note_word_id([word]))
            bot.send_message(
                chat_id,
                t('{head}\n\n{full}\n\nЦе слово ще повернеться з іншим реченням.', head=head, full=full),
                reply_markup=markup,
            )
        _ask_fill_blank(chat_id)

    def _accept_fill_blank_autocorrect(chat_id: int, word_id: int) -> None:
        """"✏️ Це автокорекція — зарахувати": the run has already moved on,
        and the word waits in the queue for its retry. Take it out and count
        it as correct; if its retry is the question on screen right now,
        move on to the next one instead."""
        state = rt()
        if state.get("mode") != FILL_BLANK or word_id not in state.get("queue", []):
            bot.send_message(chat_id, t('Це слово вже опрацьоване.'))
            return
        is_live = state.get("current") is not None and state["current"]["word_id"] == word_id
        state["queue"].remove(word_id)
        state["mistakes"] = max(0, state["mistakes"] - 1)
        if word_id in state["attempts"]:
            english = repo.get_word(word_id).english
            if english in state["repeated"]:
                state["repeated"].remove(english)
        bot.send_message(chat_id, t('Зараховано ✅ Більше не питатиму це слово в цій сесії.'))
        if is_live:
            state["current"] = None
            _ask_fill_blank(chat_id)

    def _show_fill_blank_translation(call, sentence_id: int) -> None:
        """Adds the sentence's Ukrainian translation under it, in place. The
        other buttons stay while this is still the live question."""
        sentence = repo.get_sentence(sentence_id)
        if sentence is None:
            return
        state = rt()
        current = state.get("current") if state.get("mode") == FILL_BLANK else None
        markup = None
        if current is not None and current["sentence_id"] == sentence_id:
            markup = keyboards.fill_blank_keyboard(
                current["word_id"], sentence_id, current["options"], show_translation=False
            )
        bot.edit_message_text(
            f"{call.message.text}\n\n" + t("🇺🇦 ") + sentence.translation,
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=markup,
        )

    def _finish_fill_blank(chat_id: int) -> None:
        state = rt()
        if state.get("mode") != FILL_BLANK:
            bot.send_message(chat_id, t('Ця вправа вже завершена.'))
            return
        bot.clear_step_handler_by_chat_id(chat_id)
        passed = state["total"] - len(set(state["queue"])) - len(state["no_sentence"])
        lines = [t('🧩 Речення з пропуском завершено!') if not state["queue"] else t('🧩 Вправу зупинено.')]
        lines.append(t('Правильно вставлено слів: {passed} з {state}', passed=passed, state=state['total']))
        lines.append(t('Помилок: {state}', state=state['mistakes']) if state["mistakes"] else t('Без жодної помилки!'))
        if state["repeated"]:
            lines.append(t('Довелося повторювати: ') + ", ".join(state["repeated"]))
        if state["no_sentence"]:
            lines.append(t('Не вдалося підготувати речення для {len} слів — спробуй пізніше.', len=len(state['no_sentence'])))
        vocab_session.clear_runtime(ctx.user.id)
        bot.send_message(chat_id, "\n".join(lines))

    # "full_cycle" is the old five-stage session: no longer offered as a
    # button (not in the final mode set), still reachable via v:mode:full_cycle
    # until it is deleted for good.
    _mode_starters = {
        ("full_cycle", None): _start_full_cycle,
        ("cards", CARDS_EN_UK): lambda chat_id: _start_cards(chat_id, CARDS_EN_UK),
        ("cards", CARDS_UK_EN): lambda chat_id: _start_cards(chat_id, CARDS_UK_EN),
        ("translate", None): _start_translate,
        (MATCH_MODE, None): _start_match,
        # lives in the writing section; the words menu just links to it
        (study_modes.WRITE_TEXT, None): lambda chat_id: menu.dispatch(menu.WRITING_PACK_ACTION, chat_id),
        (FILL_BLANK, FILL_BLANK_CHOICE): lambda chat_id: _start_fill_blank(chat_id, FILL_BLANK_CHOICE),
        (FILL_BLANK, FILL_BLANK_WRITE): lambda chat_id: _start_fill_blank(chat_id, FILL_BLANK_WRITE),
    }

    # ------------------------------------------------------------------
    # "✍️ Додати слово": a mode that takes words one after another until
    # the user leaves it through the menu. Each word: already in the base ->
    # say so (checked before any AI call, and once more against the
    # spelling the AI corrected it to); otherwise the AI checks it - a typo
    # gets "можливо, ви мали на увазі" buttons (`v:add:pick:<i>`, the list
    # lives in the runtime state), gibberish gets "такого слова не існує",
    # a correct word gets its translation, is stored, and gets its 3
    # fill-the-blank sentences generated right away.
    # ------------------------------------------------------------------

    ADD_MODE = "add_word"

    @bot.message_handler(commands=["add"])
    @guarded
    def handle_add(message):
        _start_add_mode(message.chat.id)

    def _start_add_mode(chat_id: int) -> None:
        state = rt()
        state.clear()
        state["mode"] = ADD_MODE
        state["suggestions"] = []
        bot.send_message(
            chat_id,
            t('✍️ Додавання слів\n\nНапиши англійське слово або вираз — я перевірю написання, покажу переклад і додам його в базу разом із 3 реченнями для режиму «Речення з пропуском». Можна додавати слова одне за одним; щоб вийти — скористайся меню внизу.'),
            reply_markup=menu.keyboard(menu.ADD_WORD_MENU),
        )
        _ask_add_word(chat_id)

    def _ask_add_word(chat_id: int, text: str | None = None) -> None:
        sent = bot.send_message(chat_id, text or t('Напиши слово:'))
        bot.clear_step_handler_by_chat_id(chat_id)  # never two live word handlers
        bot.register_next_step_handler(sent, _handle_add_word)

    @guarded
    def _handle_add_word(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            vocab_session.clear_runtime(ctx.user.id)
            menu.dispatch(nav, message.chat.id)
            return
        if rt().get("mode") != ADD_MODE:
            return  # stray text left over from an abandoned add mode
        chat_id = message.chat.id
        text = " ".join((message.text or "").split())
        if not text:
            _ask_add_word(chat_id, t('Надішли слово текстом:'))
            return
        rt()["suggestions"] = []
        if _report_existing(chat_id, text):
            _ask_add_word(chat_id, t('Наступне слово:'))
            return
        try:
            check = provider.check_word(text)
        except AIGenerationError:
            _ask_add_word(chat_id, t('Не вдалося перевірити слово, спробуй ще раз за хвилину.'))
            return
        if check.status == WORD_OK:
            _add_checked_word(chat_id, check.word, {"uk": check.translation, **check.translations})
            _ask_add_word(chat_id, t('Наступне слово:'))
        elif check.status == WORD_TYPO:
            suggestions = [
                (s.word, {"uk": s.translation, **s.translations} if s.translation else {}) for s in check.suggestions
            ]
            rt()["suggestions"] = suggestions
            lines = [t('🤔 Слова «{text}» не знайшов. Можливо, ви мали на увазі:', text=text)]
            for english, translations in suggestions:
                shown = _in_user_language(translations, english)
                lines.append(f"• {english} — {shown}" if shown else f"• {english}")
            bot.send_message(
                chat_id,
                "\n".join(lines),
                reply_markup=keyboards.add_word_suggestions_keyboard([s.word for s in check.suggestions]),
            )
            _ask_add_word(chat_id, t('Обери варіант або напиши слово ще раз:'))
        else:
            bot.send_message(chat_id, t('🚫 Слова «{text}» не існує. Перевір, що написав, і спробуй ще раз.', text=text))
            _ask_add_word(chat_id, t('Напиши слово:'))

    def _pick_add_suggestion(chat_id: int, index: int) -> None:
        state = rt()
        suggestions = state.get("suggestions") if state.get("mode") == ADD_MODE else None
        if not suggestions or index >= len(suggestions):
            bot.send_message(chat_id, t('Ці варіанти вже неактуальні.'))
            return
        state["suggestions"] = []
        english, translations = suggestions[index]
        if not _report_existing(chat_id, english):
            if translations.get("uk"):
                _add_checked_word(chat_id, english, translations)
            else:
                try:
                    _add_checked_word(chat_id, english, provider.translate_all(english))
                except AIGenerationError:
                    bot.send_message(chat_id, t('Не вдалося отримати переклад, спробуй ще раз за хвилину.'))
        _ask_add_word(chat_id, t('Наступне слово:'))

    def _report_existing(chat_id: int, english: str) -> bool:
        """Duplicates are checked in the shared dictionary (SPEC.md 4.3):
        already among the user's words - they are told so; in the dictionary
        but not theirs (another user added it) - it is added to their words
        as it is, without asking the AI again. Returns whether either was the
        case (nothing more to do)."""
        word = repo.find_word(ctx.user.id, english)
        if word is None:
            known = repo.find_in_dictionary(english, ctx.user.id)
            if known is None:
                return False
            word = repo.add_word(ctx.user.id, known.english, known.translation)
            lines = [t('✅ Додано: {english} — {translation}', english=word.english, translation=word.translation)]
            if word.usage_note:
                lines.append(f"\n💡 {word.usage_note}")
            bot.send_message(
                chat_id, "\n".join(lines),
                reply_markup=keyboards.single_button(t('🔊 Озвучити'), f"v:say:{word.id}"),
            )
            return True
        when = t('Ти його вже вивчив 🎓') if word.is_learned else t('Воно ще буде у твоїх пакетах для вивчення 📚')
        bot.send_message(
            chat_id,
            t('«{english}» — {translation}\n\nЦе слово вже є в базі, тож повторно не додаю. {when}', english=word.english, translation=word.translation, when=when),
            reply_markup=keyboards.single_button(t('🔊 Озвучити'), f"v:say:{word.id}"),
        )
        return True

    def _in_user_language(translations: dict, english: str) -> str | None:
        return i18n.pick(translations, ctx.lang, "new word", english) if translations else None

    def _add_checked_word(chat_id: int, english: str, translations: dict[str, str]) -> None:
        """`english` is known to be a correctly spelled word; `translations`
        - its translation per language ({"uk": ..., "ru": ...}, Ukrainian
        always there). Shows it in the user's language, then - unless it is a
        duplicate - stores it (every language) with its fill-the-blank
        sentences. If the sentences fail, the word is still added: the
        fill-blank mode generates them when it gets there."""
        if _report_existing(chat_id, english):
            return
        translation = translations["uk"]
        note, note_translations = None, {}
        try:
            material = provider.generate_word_material(english, translation, fb_sentences.PREPARED_PER_WORD)
            generated, note, note_translations = material.sentences, material.usage_note, material.usage_note_translations
        except AIGenerationError:
            generated = []
        example = None
        if generated and not getattr(provider, "is_fake", False):
            example = generated[0].sentence.replace(fb_sentences.BLANK, generated[0].answer)
        word = repo.add_word(ctx.user.id, english, translation, example)
        for lang, text in translations.items():
            if lang != i18n.DEFAULT_LANGUAGE:
                repo.set_word_translation(word.id, lang, translation=text)
        fb_sentences.save_generated(repo, provider, word.id, generated)
        if note:
            repo.set_usage_note(word.id, note)
            for lang, text in note_translations.items():
                repo.set_word_translation(word.id, lang, usage_note=text)
        word = repo.get_word(word.id)  # in the user's language now
        lines = [t('✅ Додано: {english} — {translation}', english=word.english, translation=word.translation)]
        if word.usage_note:
            lines.append(f"\n💡 {word.usage_note}")
        if generated:
            lines.append(t('\nРечення для вправи «Речення з пропуском» ({len}):', len=len(generated)))
            lines.extend(
                f"• {s.sentence.replace(fb_sentences.BLANK, s.answer)}\n  "
                f"{_in_user_language({'uk': s.translation, **s.translations}, english)}"
                for s in generated
            )
        else:
            lines.append(t("\nРечення зараз не вдалося згенерувати — вони з'являться, коли слово дійде до вправи."))
        bot.send_message(
            chat_id,
            "\n".join(lines),
            reply_markup=keyboards.single_button(t('🔊 Озвучити'), f"v:say:{word.id}"),
        )

    # ------------------------------------------------------------------
    # stage dispatch
    # ------------------------------------------------------------------

    def _start_stage(chat_id: int, stage: str) -> None:
        rt()["index"] = 0
        if stage == STAGE_FLASHCARDS:
            _send_flashcard(chat_id, 0)
        elif stage == STAGE_MULTIPLE_CHOICE:
            _send_mc_question(chat_id, 0)
        elif stage == STAGE_WRITE:
            _ask_write(chat_id, 0)
        elif stage == STAGE_SENTENCES:
            rt()["groups"] = exercises.group_words_for_sentences(rt()["words"])
            _ask_sentence(chat_id, 0)
        elif stage == STAGE_READING:
            _send_reading(chat_id)

    def _advance_stage(chat_id: int) -> None:
        state = rt()
        session = state["session"]
        next_stage = STAGE_ORDER[STAGE_ORDER.index(session.stage) + 1]
        session.stage = next_stage
        if not state.get("practice_mode"):
            repo.update_stage(session.id, next_stage)
        _start_stage(chat_id, next_stage)

    def _start_practice_repeat(chat_id: int) -> None:
        session = repo.get_session_by_date(ctx.user.id, clock.today())
        if session is None:
            return
        state = rt()
        state.clear()
        state["session"] = session
        state["words"] = repo.get_words_by_ids(session.all_word_ids)
        state["results"] = {}
        state["practice_mode"] = True
        state["mc_options"] = {}
        bot.send_message(chat_id, t('Вільне повторення (не впливає на прогрес):'))
        _start_stage(chat_id, STAGE_FLASHCARDS)

    # ------------------------------------------------------------------
    # flashcards
    # ------------------------------------------------------------------

    def _send_flashcard(chat_id: int, index: int) -> None:
        words = rt()["words"]
        word = words[index]
        text = f"{keyboards.progress_bar(index + 1, len(words))}\n\n*{word.english}*"
        bot.send_message(
            chat_id, text, parse_mode="Markdown", reply_markup=keyboards.flashcard_keyboard(index, False)
        )

    def _reveal_flashcard(call, index: int) -> None:
        word = rt()["words"][index]
        if not word.example:
            try:
                example = provider.generate_example(word.english, word.translation)
                repo.set_example(word.id, example)
                word.example = example
            except AIGenerationError:
                word.example = ""
        text = f"*{word.english}* — _{word.translation}_"
        if word.example:
            text += f"\n\n{word.example}"
        bot.edit_message_text(
            text,
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            parse_mode="Markdown",
            reply_markup=keyboards.flashcard_keyboard(index, True),
        )

    # ------------------------------------------------------------------
    # pronunciation (free TTS, no Claude tokens involved)
    # ------------------------------------------------------------------

    def _send_word_audio(chat_id: int, word) -> None:
        if not speech.send_speech(bot, chat_id, word.english, caption=word.english):
            bot.send_message(chat_id, t('Не вдалося згенерувати озвучення, спробуй ще раз.'))

    def _say_flashcard(call, index: int) -> None:
        words = rt().get("words") or []
        if index < len(words):  # a button left from an earlier session voices nothing
            _send_word_audio(call.message.chat.id, words[index])

    def _say_word_by_id(call, word_id: int) -> None:
        word = repo.get_word(word_id)
        if word is not None:
            _send_word_audio(call.message.chat.id, word)

    # ------------------------------------------------------------------
    # multiple choice
    # ------------------------------------------------------------------

    def _send_mc_question(chat_id: int, index: int) -> None:
        state = rt()
        words = state["words"]
        word = words[index]
        if index not in state["mc_options"]:
            state["mc_options"][index] = exercises.build_multiple_choice_options(repo, word)
        options, _ = state["mc_options"][index]
        text = t('{bar}\n\nЯкий переклад слова *{english}*?', bar=keyboards.progress_bar(index + 1, len(words)), english=word.english)
        bot.send_message(
            chat_id, text, parse_mode="Markdown",
            reply_markup=keyboards.options_keyboard("v:mc", index, options),
        )

    def _handle_mc_answer(call, index: int, choice: int) -> None:
        state = rt()
        word = state["words"][index]
        options, correct_index = state["mc_options"][index]
        correct = choice == correct_index
        state["results"].setdefault(word.id, {})["mc_correct"] = correct
        if not state.get("practice_mode"):
            repo.log_review(word.id, clock.today(), EXERCISE_MULTIPLE_CHOICE, 5 if correct else 1)
        feedback = t('✅ Правильно!') if correct else t('❌ Правильна відповідь: {options}', options=options[correct_index])
        bot.send_message(call.message.chat.id, feedback)
        if index + 1 < len(state["words"]):
            _send_mc_question(call.message.chat.id, index + 1)
        else:
            _advance_stage(call.message.chat.id)

    # ------------------------------------------------------------------
    # write the answer
    # ------------------------------------------------------------------

    def _ask_write(chat_id: int, index: int) -> None:
        words = rt()["words"]
        word = words[index]
        text = (
            t('{bar}\n\nНапиши переклад слова: *{english}*', bar=keyboards.progress_bar(index + 1, len(words)), english=word.english) + menu.hint()
        )
        sent = bot.send_message(chat_id, text, parse_mode="Markdown")
        bot.register_next_step_handler(sent, _handle_write_answer, index=index)

    @guarded
    def _handle_write_answer(message, index: int) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            vocab_session.clear_runtime(ctx.user.id)
            menu.dispatch(nav, message.chat.id)
            return
        state = rt()
        word = state["words"][index]
        correct = exercises.check_write_answer(message.text, word.translation)
        state["results"].setdefault(word.id, {})["write_correct"] = correct
        if not state.get("practice_mode"):
            repo.log_review(word.id, clock.today(), EXERCISE_WRITE, 5 if correct else 1)
        feedback = t('✅ Правильно!') if correct else t('❌ Правильна відповідь: {translation}', translation=word.translation)
        bot.send_message(message.chat.id, feedback)
        if index + 1 < len(state["words"]):
            _ask_write(message.chat.id, index + 1)
        else:
            _advance_stage(message.chat.id)

    # ------------------------------------------------------------------
    # sentences
    # ------------------------------------------------------------------

    def _ask_sentence(chat_id: int, group_index: int) -> None:
        groups = rt()["groups"]
        group = groups[group_index]
        words_str = ", ".join(w.english for w in group)
        text = (
            t('{bar}\n\nСклади ОДНЕ речення англійською з цими словами (форми можна змінювати): {str}', bar=keyboards.progress_bar(group_index + 1, len(groups)), str=words_str) + menu.hint()
        )
        sent = bot.send_message(chat_id, text)
        bot.register_next_step_handler(sent, _handle_sentence_answer, group_index=group_index)

    @guarded
    def _handle_sentence_answer(message, group_index: int) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            vocab_session.clear_runtime(ctx.user.id)
            menu.dispatch(nav, message.chat.id)
            return
        state = rt()
        groups = state["groups"]
        group = groups[group_index]
        try:
            feedback = provider.check_sentence(message.text, [w.english for w in group], ctx.lang)
        except AIGenerationError:
            bot.send_message(message.chat.id, t('Не вдалося перевірити, спробуй ще раз за хвилину.'))
            sent = bot.send_message(message.chat.id, t('Напиши речення ще раз:'))
            bot.register_next_step_handler(sent, _handle_sentence_answer, group_index=group_index)
            return
        for w in group:
            state["results"].setdefault(w.id, {})["sentence_correct"] = feedback.correct
            if not state.get("practice_mode"):
                repo.log_review(w.id, clock.today(), EXERCISE_SENTENCE, 5 if feedback.correct else 1)
        icon = "✅" if feedback.correct else "❌"
        bot.send_message(message.chat.id, f"{icon} {feedback.message}")
        if group_index + 1 < len(groups):
            _ask_sentence(message.chat.id, group_index + 1)
        else:
            _advance_stage(message.chat.id)

    # ------------------------------------------------------------------
    # reading
    # ------------------------------------------------------------------

    def _send_reading(chat_id: int) -> None:
        words = rt()["words"]
        try:
            text = provider.generate_reading_text([w.english for w in words])
        except AIGenerationError:
            bot.send_message(
                chat_id,
                t('Не вдалося згенерувати текст, спробуй ще раз за хвилину.'),
                reply_markup=keyboards.single_button(t('Спробувати ще'), "v:read:retry"),
            )
            return
        bot.send_message(chat_id, text, reply_markup=keyboards.single_button(t('Готово ✅'), "v:read:done"))

    def _finish_reading(chat_id: int) -> None:
        state = rt()
        session = state["session"]
        if state.get("practice_mode"):
            bot.send_message(chat_id, t('Гарне повторення! 🎉'))
        else:
            vocab_session.finalize_session(repo, session, state["results"])
            bot.send_message(chat_id, t('День завершено! 🎉 Прогрес слів оновлено. До зустрічі завтра!'))
        vocab_session.clear_runtime(ctx.user.id)

    # ------------------------------------------------------------------
    # callback routing
    # ------------------------------------------------------------------

    @bot.callback_query_handler(func=lambda c: c.data.startswith("v:"))
    @guarded
    def handle_vocab_callback(call) -> None:
        bot.answer_callback_query(call.id)
        parts = call.data.split(":")
        action = parts[1]
        chat_id = call.message.chat.id
        if "say" in parts and speech.is_repeat_tap(chat_id, call.data):
            return  # a double tap on "🔊": one tap, one voice message

        if action == "mode":
            _start_mode(chat_id, parts[2], parts[3] if len(parts) > 3 else None)
        elif action == "hub":
            _show_today(chat_id)
        elif action == "pack":
            if parts[2] == "yes":
                # drop the Так/Ні buttons so the answer can't be sent twice
                bot.edit_message_text(t('{text} — так', text=call.message.text), chat_id=chat_id, message_id=call.message.message_id)
                _mark_pack_learned(chat_id)
            else:
                bot.edit_message_text(
                    t('Добре, пакет лишається — вчимо далі.'), chat_id=chat_id, message_id=call.message.message_id
                )
        elif action == "repeat":
            _start_practice_repeat(chat_id)
        elif action == "fc":
            sub, idx = parts[2], int(parts[3])
            if sub == "show":
                _reveal_flashcard(call, idx)
            elif sub == "say":
                _say_flashcard(call, idx)
            elif idx + 1 < len(rt()["words"]):
                _send_flashcard(chat_id, idx + 1)
            else:
                _advance_stage(chat_id)
        elif action == "say":
            _say_word_by_id(call, int(parts[2]))
        elif action == "note":
            _send_usage_note(chat_id, int(parts[2]))
        elif action == "cards":
            sub = parts[2]
            if sub == "round":
                _restart_cards_round(chat_id)
            elif sub == "done":
                _finish_cards(chat_id)
            else:
                word_id = int(parts[3])
                if sub == "show":
                    _reveal_card(call, word_id)
                elif sub == "say":
                    _say_card(call, word_id)
                elif sub == "know":
                    _mark_card(chat_id, word_id, True)
                elif sub == "again":
                    _mark_card(chat_id, word_id, False)
                elif sub == "undo":
                    _undo_card(chat_id, word_id)
        elif action == "mt":
            sub = parts[2]
            if sub in ("l", "r"):
                _match_pick(call, sub, int(parts[3]))
            elif sub == "next":
                _next_match_round(chat_id)
            elif sub == "done":
                _match_summary(chat_id)
        elif action == "add":
            if parts[2] == "pick":
                _pick_add_suggestion(chat_id, int(parts[3]))
        elif action == "tr":
            if parts[2] == "ok":
                _accept_autocorrect(chat_id, int(parts[3]))
        elif action == "fb":
            sub = parts[2]
            if sub == "tr":
                _show_fill_blank_translation(call, int(parts[3]))
            elif sub == "pick":
                _pick_fill_blank_option(chat_id, int(parts[3]), int(parts[4]))
            elif sub == "skip":
                _skip_fill_blank(chat_id, int(parts[3]))
            elif sub == "ok":
                _accept_fill_blank_autocorrect(chat_id, int(parts[3]))
            elif sub == "done":
                _finish_fill_blank(chat_id)
        elif action == "mc":
            _handle_mc_answer(call, int(parts[2]), int(parts[3]))
        elif action == "read":
            if parts[2] == "done":
                _finish_reading(chat_id)
            elif parts[2] == "retry":
                _send_reading(chat_id)

    actions = {
        "today": _show_today,
        "words": _show_words_menu,
        "add": _start_add_mode,
        menu.PACK_LEARNED_ACTION: _confirm_pack_learned,
    }
    for mode in study_modes.STUDY_MODES:
        actions[menu.mode_action(mode.key)] = lambda chat_id, key=mode.key: _start_mode(chat_id, key)
        for variant in mode.variants:
            actions[menu.mode_action(mode.key, variant.key)] = (
                lambda chat_id, key=mode.key, variant_key=variant.key: _start_mode(chat_id, key, variant_key)
            )
    return actions
