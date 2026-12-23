"""🎙 Говоріння and voice input everywhere.

A voice message is turned into text by local Whisper (core/speech/transcribe.py,
free) in a worker thread, so polling never waits for it. Then:
- if the bot is waiting for typed text (a writing task, a translation, a
  sentence, ...), the recognised text goes there as if it were typed;
- otherwise, and in "🎙 Говоріння", the AI (one request) lists what was said
  wrong or unnaturally, explains how to use the misused words and shows the
  same thing said naturally.
"""

import logging

from core.common.ai.provider import AIGenerationError
from core.common.i18n import t
from core.speech import transcribe as stt
from core.speech.models import SpeechReview
from core.writing import analysis
from interfaces.telegram import menu
from interfaces.telegram.context import BotContext, require_access

logger = logging.getLogger(__name__)

MIN_WORDS = 2
TELEGRAM_LIMIT = 4000


def review_text(review: SpeechReview) -> str:
    lines = []
    if review.summary:
        lines.append(f"💬 {review.summary}\n")
    if review.errors:
        lines.append(t('🔍 Помилки ({v}):', v=len(review.errors)))
        for n, error in enumerate(review.errors, 1):
            lines.append(f"\n{n}. «{error.fragment}» → «{error.correction}»")
            if error.explanation:
                lines.append(f"   {error.explanation}")
    else:
        lines.append(t('🔍 Помилок не знайдено 🎉'))
    if review.natural:
        lines.append(t('\n✅ Природніше:\n') + review.natural)
    return "\n".join(lines)[:TELEGRAM_LIMIT]


def register(ctx: BotContext) -> dict:
    bot = ctx.bot
    guarded = require_access(bot)
    original_process = bot.process_new_messages

    def _show_section(chat_id: int) -> None:
        bot.send_message(
            chat_id,
            t("🎙 *Говоріння*\n\nНадішли голосове повідомлення англійською (до 2 хв): я розпізнаю його й покажу, що сказано неправильно чи неприродно, як правильно вжити слова і як сказати природніше. Можна й текстом.\n\nГолосом можна відповідати й в інших режимах (письмо, переклад, речення): бот розпізнає мовлення й прийме його як текст."),
            parse_mode="Markdown",
            reply_markup=menu.keyboard(menu.SPEAKING_MENU),
        )
        _wait(chat_id)

    def _wait(chat_id: int) -> None:
        bot.clear_step_handler_by_chat_id(chat_id)
        bot.register_next_step_handler_by_chat_id(chat_id, _handle_speech)

    @guarded
    def _handle_speech(message) -> None:
        nav = menu.navigation_action(message.text)
        if nav:
            menu.dispatch(nav, message.chat.id)
            return
        chat_id = message.chat.id
        text = (message.text or "").strip()
        if analysis.count_words(text) < MIN_WORDS:
            bot.send_message(chat_id, t('Скажи або напиши хоча б одне речення англійською 🙂'))
            _wait(chat_id)
            return
        _review(chat_id, text, spoken=bool(getattr(message, "voice_transcript", False)))
        _wait(chat_id)

    def _review(chat_id: int, text: str, spoken: bool) -> None:
        bot.send_message(chat_id, t('⏳ Розбираю сказане…'))
        try:
            review = ctx.provider.review_speech(text, spoken, ctx.lang)
        except AIGenerationError:
            bot.send_message(chat_id, t('Не вдалося розібрати сказане. Спробуй ще раз за хвилину.'))
            return
        ctx.record_activity(chat_id)
        bot.send_message(chat_id, review_text(review))

    def _waiting_for_text(chat_id: int) -> bool:
        return bool(getattr(bot.next_step_backend, "handlers", {}).get(chat_id))

    @guarded
    def _on_voice(message) -> None:
        chat_id = message.chat.id
        media = message.voice or message.audio
        if media.duration and media.duration > stt.MAX_SECONDS:
            bot.send_message(chat_id, t('Голосове задовге: до {v} с, будь ласка.', v=stt.MAX_SECONDS))
            return
        bot.send_message(chat_id, t('🎙 Розпізнаю мовлення…'))
        try:
            audio = bot.download_file(bot.get_file(media.file_id).file_path)
            text = stt.transcribe(audio)
        except Exception:
            logger.exception("Voice message could not be transcribed")
            bot.send_message(chat_id, t('Не вдалося розпізнати голосове. Спробуй ще раз або напиши текстом.'))
            return
        if not text:
            bot.send_message(chat_id, t('Не почув англійських слів. Спробуй ще раз, ближче до мікрофона.'))
            return
        bot.send_message(chat_id, t('🎙 Розпізнано: «{text}»', text=text))
        if _waiting_for_text(chat_id):
            # the mode that waits for typed text gets it, as if it were typed
            message.text = text
            message.content_type = "text"
            message.voice_transcript = True
            original_process([message])
            return
        bot.send_message(chat_id, t('🎙 Режим «Говоріння»: надсилай ще голосові.'),
                         reply_markup=menu.keyboard(menu.SPEAKING_MENU))
        _review(chat_id, text, spoken=True)
        _wait(chat_id)

    def process_new_messages(new_messages):
        rest = []
        for message in new_messages:
            if message.content_type in ("voice", "audio") and message.chat.type == "private":
                bot._exec_task(_on_voice, message)  # a worker thread, bound to the sender
            else:
                rest.append(message)
        if rest:
            original_process(rest)

    bot.process_new_messages = process_new_messages

    @bot.message_handler(commands=["speak"])
    @guarded
    def handle_speak(message):
        _show_section(message.chat.id)

    return {"speaking": _show_section}
