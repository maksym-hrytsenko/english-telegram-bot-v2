import logging
import shutil
from datetime import timedelta
from pathlib import Path

import telebot

import config
from core.common import clock
from core.common.ai.claude_provider import ClaudeProvider
from core.common.ai.fake_provider import FakeProvider
from core.common.ai.provider import LLMProvider
from core.common.storage.db import Database
from core.common.storage.users import get_or_create_singleton_user
from core.grammar.content import sync_content as sync_grammar_content
from core.vocab.frequency import sync_content as sync_word_frequency
from core.vocab.notes import sync_content as sync_usage_notes
from core.vocab.sentences import sync_content as sync_vocab_sentences
from core.grammar.repository import GrammarRepository
from core.grammar.topics import CURATED_TOPICS
from core.notifications.repository import NotificationRepository
from core.notifications.scheduler import NotificationScheduler
from core.practice.content import sync_content as sync_practice_content
from core.practice.repository import PracticeRepository
from core.terms.content import sync_content as sync_professional_terms
from core.terms.repository import TermsRepository
from core.vocab.repository import VocabRepository
from core.motivation.streak import MEDALS, compute_streak, next_medal
from interfaces.telegram import menu
from interfaces.telegram.context import BotContext, require_access
from interfaces.telegram.handlers import grammar, notifications, practice, terms, vocab, writing

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

HELP_TEXT = (
    "*Що вміє бот:*\n\n"
    "/today — слова на день (10 нових + 10 вивчених) і вибір режиму вивчення\n"
    "/add — додати нове слово вручну\n"
    "/grammar — граматика: по програмі, список тем, повторення\n"
    "/practice — тренування: 8 типів завдань окремо або міксом\n"
    "/write — письмо: текст на тему чи зі словами пакета, AI оцінює й виправляє\n"
    "/terms — професійні IT-терміни з курсу Python: картки й переклад\n"
    "/notify — налаштування фонових нагадувань\n"
    "/stats — статистика по всіх модулях\n"
    "/menu — показати меню внизу екрана\n"
    "/help — цей список"
)

GREETING_TEXT = "👋 Привіт! Обери дію в меню внизу або команду.\n\n" + HELP_TEXT


def build_provider() -> LLMProvider:
    if config.ANTHROPIC_API_KEY:
        return ClaudeProvider()
    logger.warning(
        "ANTHROPIC_API_KEY не задано - бот працює в test mode на FakeProvider "
        "(AI-відповіді фейкові, без реальних викликів Claude API)."
    )
    return FakeProvider()


def resolve_db_path() -> str:
    """In TEST_MODE, work on a disposable copy of the real database instead
    of the real file, so anything done in a test run (marking words learned,
    finishing sessions, ...) never affects the real data - the copy is
    recreated fresh from the real DB every time the bot starts."""
    if not config.TEST_MODE:
        return config.DB_PATH

    real_path = Path(config.DB_PATH)
    test_path = real_path.with_name(real_path.stem + ".test" + real_path.suffix)
    if real_path.exists():
        test_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(real_path, test_path)
    else:
        test_path.unlink(missing_ok=True)

    logger.warning(
        "TEST MODE: working on a disposable copy of the database (%s). Changes here "
        "will NOT affect %s - restart the bot to reset back to the real data.",
        test_path,
        real_path,
    )
    return str(test_path)


def build_context(bot: telebot.TeleBot, db_path: str | None = None, provider: LLMProvider | None = None) -> BotContext:
    db = Database(db_path or config.DB_PATH)
    db.init_schema()
    user = get_or_create_singleton_user(db, config.ALLOWED_TELEGRAM_USER_ID)

    grammar_repo = GrammarRepository(db)
    grammar_repo.seed_if_empty(CURATED_TOPICS)
    sync_grammar_content(grammar_repo)
    vocab_repo = VocabRepository(db)
    sync_vocab_sentences(vocab_repo, user.id)
    sync_word_frequency(vocab_repo, user.id)
    sync_usage_notes(vocab_repo, user.id)
    practice_repo = PracticeRepository(db)
    sync_practice_content(practice_repo)
    sync_professional_terms(TermsRepository(db))

    return BotContext(
        bot=bot,
        user=user,
        provider=provider or build_provider(),
        db=db,
        vocab_repo=vocab_repo,
        grammar_repo=grammar_repo,
        practice_repo=practice_repo,
        notif_repo=NotificationRepository(db),
    )


def _motivation_text(ctx: BotContext, streak) -> str:
    lines = [f"🔥 *Серія:* {streak.days} дн. поспіль" + ("" if streak.active_today or not streak.days else " (сьогодні ще не займався)")]
    if streak.frozen:
        lines.append("🧊 Заморожено днів (1 пропуск на тиждень не рве серію): " + ", ".join(d.strftime("%d.%m") for d in streak.frozen))
    upcoming = next_medal(streak.days)
    if upcoming:
        lines.append(f"До медалі {upcoming.emoji} «{upcoming.title}»: ще {upcoming.days - streak.days} дн.")
    awarded = ctx.motivation_repo.awarded(ctx.user.id)
    medals = [m for m in MEDALS if m.code in awarded]
    lines.append("🏅 *Досягнення:* " + (", ".join(f"{m.emoji} {m.title}" for m in medals) if medals else "ще немає"))
    return "\n".join(lines)


def _writing_stats_text(ctx: BotContext) -> str:
    count, average, best = ctx.writing_repo.stats(ctx.user.id)
    text = f"*Письмо:*\nнаписано текстів: {count}"
    if average is not None:
        text += f", середня оцінка (останні 5): {average:.1f}/20, найкраща: {best}/20"
    return text


def _build_stats_text(ctx: BotContext) -> str:
    today = clock.today()
    vocab_counts = ctx.vocab_repo.counts_by_status(ctx.user.id)
    streak = compute_streak(ctx.motivation_repo.active_days(ctx.user.id), today)
    accuracy = ctx.vocab_repo.recent_accuracy(ctx.user.id, 50)
    due_today = ctx.vocab_repo.count_due(ctx.user.id, today)
    due_tomorrow = ctx.vocab_repo.count_due(ctx.user.id, today + timedelta(days=1))
    accuracy_text = f"{accuracy:.0%}" if accuracy is not None else "н/д"

    grammar_counts = ctx.grammar_repo.counts_by_status()
    practice_stats = ctx.practice_repo.get_stats(ctx.user.id)

    return (
        "📊 *Статистика*\n\n"
        f"{_motivation_text(ctx, streak)}\n\n"
        "*Слова:*\n"
        f"вивчено: {ctx.vocab_repo.count_learned(ctx.user.id)} з {ctx.vocab_repo.count_words(ctx.user.id)}\n"
        f"нових: {vocab_counts.get('new', 0)}, вивчається: {vocab_counts.get('learning', 0)}, "
        f"повторення: {vocab_counts.get('review', 0)}\n"
        f"точність (останні 50 повторень): {accuracy_text}\n"
        f"due сьогодні/завтра: {due_today}/{due_tomorrow}\n\n"
        "*Граматика:*\n"
        f"завершено: {grammar_counts.get('completed', 0)}, вивчається: {grammar_counts.get('learning', 0)}, "
        f"не почато: {grammar_counts.get('not_started', 0)}\n\n"
        "*Тренування:*\n"
        f"зіграно раундів: {practice_stats.rounds_played}, рекорд бліцу: {practice_stats.blitz_best}\n"
        f"завдань у роботі над помилками: {practice_stats.mistakes}\n\n"
        f"{_writing_stats_text(ctx)}"
    )


def register_core_commands(ctx: BotContext) -> dict:
    bot = ctx.bot
    guarded = require_access(bot)

    @bot.message_handler(commands=["start", "menu"])
    @guarded
    def handle_start(message):
        _show_menu(message.chat.id)

    def _show_menu(chat_id: int) -> None:
        bot.send_message(chat_id, GREETING_TEXT, parse_mode="Markdown", reply_markup=menu.keyboard())

    @bot.message_handler(commands=["help"])
    @guarded
    def handle_help(message):
        bot.send_message(message.chat.id, HELP_TEXT, parse_mode="Markdown")

    @bot.message_handler(commands=["stats"])
    @guarded
    def handle_stats(message):
        _show_stats(message.chat.id)

    def _show_stats(chat_id: int) -> None:
        bot.send_message(chat_id, _build_stats_text(ctx), parse_mode="Markdown")

    return {"menu": _show_menu, "stats": _show_stats}


def register_navigation_fallback(ctx: BotContext) -> None:
    """Catches a menu-button tap (or /menu) sent while nothing else is
    waiting for text input, so the persistent bottom menu can always
    navigate somewhere even outside a next-step flow."""
    bot = ctx.bot
    guarded = require_access(bot)

    @bot.message_handler(func=lambda m: menu.navigation_action(m.text) is not None)
    @guarded
    def handle_menu_navigation(message):
        action = menu.navigation_action(message.text)
        menu.dispatch(action, message.chat.id)


def register_all_handlers(ctx: BotContext) -> None:
    actions: dict = {}
    actions.update(register_core_commands(ctx))
    actions.update(vocab.register(ctx))
    actions.update(grammar.register(ctx))
    actions.update(practice.register(ctx))
    actions.update(notifications.register(ctx))
    actions.update(writing.register(ctx))
    actions.update(terms.register(ctx))
    menu.register_actions(actions)
    register_navigation_fallback(ctx)


def main() -> None:
    if not config.TELEGRAM_BOT_TOKEN:
        raise SystemExit(
            "TELEGRAM_BOT_TOKEN не задано в .env. Встав токен від @BotFather у файл "
            "`.env` (рядок TELEGRAM_BOT_TOKEN=...) і запусти бота знову."
        )

    # Regular messages (replies, exercises) are delivered silently: no sound,
    # no banner. Only the reminder scheduler opts back in explicitly.
    bot = telebot.TeleBot(config.TELEGRAM_BOT_TOKEN, parse_mode=None, disable_notification=True)
    ctx = build_context(bot, db_path=resolve_db_path())
    register_all_handlers(ctx)

    scheduler = NotificationScheduler(bot, ctx.user, ctx.notif_repo, ctx.vocab_repo, ctx.motivation_repo)
    scheduler.start()

    logger.info("Bot started (user_id=%s, telegram_id=%s)", ctx.user.id, ctx.user.telegram_id)
    bot.infinity_polling()


if __name__ == "__main__":
    main()
