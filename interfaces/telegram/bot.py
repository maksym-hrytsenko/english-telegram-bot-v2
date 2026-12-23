from core.common.i18n import t
import logging
import shutil
from datetime import timedelta
from pathlib import Path

import telebot
from telebot import types

import config
from core.common import clock, i18n, usage_log
from core.common.ai.claude_provider import ClaudeProvider
from core.common.ai.fake_provider import FakeProvider
from core.common.ai.provider import LLMProvider
from core.common.storage.db import Database
from core.common.storage import users as user_store
from core.common.storage.users import get_or_create_singleton_user
from core.grammar.content import sync_content as sync_grammar_content
from core.grammar.translations import sync_content as sync_grammar_translations
from core.vocab.frequency import sync_content as sync_word_frequency
from core.vocab.levels import sync_content as sync_word_levels
from core.vocab.notes import sync_content as sync_usage_notes
from core.vocab.translations import sync_content as sync_word_base_translations
from core.vocab.sentences import sync_content as sync_vocab_sentences
from core.grammar.repository import GrammarRepository
from core.grammar.topics import CURATED_TOPICS
from core.notifications.repository import NotificationRepository
from core.notifications.scheduler import NotificationScheduler
from core.practice.content import sync_content as sync_practice_content
from core.practice.translations import sync_content as sync_practice_translations
from core.practice.repository import PracticeRepository
from core.terms.content import sync_content as sync_professional_terms
from core.terms.repository import TermsRepository
from core.vocab import levels as word_levels
from core.vocab import session as vocab_session
from core.vocab.repository import VocabRepository
from core.motivation.streak import MEDALS, compute_streak, next_medal
from interfaces.telegram import menu
from interfaces.telegram.context import ACCESS_GRANTED_TEXT, BotContext, bind_users, require_access
from interfaces.telegram.handlers import grammar, notifications, practice, rating, reader, speaking, terms, vocab, writing

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

HELP_TEXT = (
    '*Що вміє бот:*\n\n/today — слова на день (10 нових + 10 вивчених) і вибір режиму вивчення\n/add — додати нове слово вручну\n/grammar — граматика: по програмі, список тем, повторення\n/practice — тренування: 8 типів завдань окремо або міксом\n/write — письмо: текст на тему чи зі словами пакета, AI оцінює й виправляє\n/speak — говоріння: голосове англійською, AI показує помилки й як сказати правильно (голосом можна відповідати й в інших режимах)\n/terms — професійні IT-терміни з курсу Python: картки й переклад\n/notify — налаштування фонових нагадувань\n/language — мова, якою вивчаєш англійську\n/levels — рівні англійської (A1–C2), з яких давати нові слова\n/reader — підключити Lexi Reader: слова з книг додаються сюди й першими йдуть у нові пакети\n/stats — статистика по всіх модулях\n/rating — рейтинг тижня: хто більше займається\n/menu — показати меню внизу екрана\n/help — цей список'
)

GREETING_TEXT = '👋 Привіт! Обери дію в меню внизу або команду.'
LANGUAGE_PROMPT = (
    '🌐 Якою мовою тобі зручніше вивчати англійську?\n🌐 На каком языке тебе удобнее учить английский?'
)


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
    sync_grammar_translations(grammar_repo)
    vocab_repo = VocabRepository(db)
    sync_vocab_sentences(vocab_repo)
    sync_word_frequency(vocab_repo)
    sync_word_levels(vocab_repo)
    sync_usage_notes(vocab_repo)
    sync_word_base_translations(vocab_repo)
    practice_repo = PracticeRepository(db)
    sync_practice_content(practice_repo)
    sync_practice_translations(practice_repo)
    sync_professional_terms(TermsRepository(db))

    bind_users(bot, db)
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
    lines = [t('🔥 *Серія:* {days} дн. поспіль', days=streak.days) + ("" if streak.active_today or not streak.days else t(' (сьогодні ще не займався)'))]
    if streak.frozen:
        lines.append(t('🧊 Заморожено днів (1 пропуск на тиждень не рве серію): ') + ", ".join(d.strftime("%d.%m") for d in streak.frozen))
    upcoming = next_medal(streak.days)
    if upcoming:
        lines.append(t('До медалі {emoji} «{title}»: ще {v} дн.', emoji=upcoming.emoji, title=t(upcoming.title), v=upcoming.days - streak.days))
    awarded = ctx.motivation_repo.awarded(ctx.user.id)
    medals = [m for m in MEDALS if m.code in awarded]
    lines.append(t('🏅 *Досягнення:* ') + (", ".join(f"{m.emoji} {t(m.title)}" for m in medals) if medals else t('ще немає')))
    return "\n".join(lines)


def _writing_stats_text(ctx: BotContext) -> str:
    count, average, best = ctx.writing_repo.stats(ctx.user.id)
    text = t('*Письмо:*\nнаписано текстів: {count}', count=count)
    if average is not None:
        text += t(', середня оцінка (останні 5): {average:.1f}/20, найкраща: {best}/20', average=average, best=best)
    return text


def _build_stats_text(ctx: BotContext) -> str:
    today = clock.today()
    vocab_counts = ctx.vocab_repo.counts_by_status(ctx.user.id)
    streak = compute_streak(ctx.motivation_repo.active_days(ctx.user.id), today)
    accuracy = ctx.vocab_repo.recent_accuracy(ctx.user.id, 50)
    due_today = ctx.vocab_repo.count_due(ctx.user.id, today)
    due_tomorrow = ctx.vocab_repo.count_due(ctx.user.id, today + timedelta(days=1))
    accuracy_text = f"{accuracy:.0%}" if accuracy is not None else t('н/д')

    grammar_counts = ctx.grammar_repo.counts_by_status()
    practice_stats = ctx.practice_repo.get_stats(ctx.user.id)

    return (
        t('📊 *Статистика*\n\n{v}\n\n*Слова:*\nвивчено: {v2} з {v3}\nнових: {v4}, вивчається: {v5}, повторення: {v6}\nточність (останні 50 повторень): {accuracy_text}\ndue сьогодні/завтра: {due_today}/{due_tomorrow}\n\n*Граматика:*\nзавершено: {v7}, вивчається: {v8}, не почато: {v9}\n\n*Тренування:*\nзіграно раундів: {rounds_played}, рекорд бліцу: {blitz_best}\nзавдань у роботі над помилками: {mistakes}\n\n{v10}', v=_motivation_text(ctx, streak), v2=ctx.vocab_repo.count_learned(ctx.user.id), v3=ctx.vocab_repo.count_words(ctx.user.id), v4=vocab_counts.get('new', 0), v5=vocab_counts.get('learning', 0), v6=vocab_counts.get('review', 0), accuracy_text=accuracy_text, due_today=due_today, due_tomorrow=due_tomorrow, v7=grammar_counts.get('completed', 0), v8=grammar_counts.get('learning', 0), v9=grammar_counts.get('not_started', 0), rounds_played=practice_stats.rounds_played, blitz_best=practice_stats.blitz_best, mistakes=practice_stats.mistakes, v10=_writing_stats_text(ctx))
    )


def register_core_commands(ctx: BotContext) -> dict:
    bot = ctx.bot
    guarded = require_access(bot)

    i18n.set_current_language_provider(lambda: ctx.lang)

    @bot.message_handler(commands=["start", "menu"])
    @guarded
    def handle_start(message):
        if ctx.user.language is None:  # first start: choose the language first
            _ask_language(message.chat.id, onboarding=True)
            return
        _show_menu(message.chat.id)

    def _show_menu(chat_id: int) -> None:
        text = ctx.t(GREETING_TEXT) + "\n\n" + ctx.t(HELP_TEXT)
        bot.send_message(chat_id, text, parse_mode="Markdown", reply_markup=menu.keyboard())

    def _ask_language(chat_id: int, onboarding: bool = False) -> None:
        """Language picker: at the first /start (before anything else) and
        from "⚙️ Налаштування" / /language at any time."""
        markup = types.InlineKeyboardMarkup()
        for code, name in i18n.LANGUAGES.items():
            mark = "✅ " if not onboarding and code == ctx.lang else ""
            markup.add(types.InlineKeyboardButton(f"{mark}{name}", callback_data=f"lang:{code}"))
        text = LANGUAGE_PROMPT
        if not onboarding:
            text += "\n\n" + ctx.t("Прогрес (вивчені слова, пакети, граматика, серія) при зміні мови зберігається.")
        bot.send_message(chat_id, text, reply_markup=markup)

    @bot.callback_query_handler(func=lambda c: c.data.startswith("lang:"))
    @guarded
    def handle_language_choice(call):
        bot.answer_callback_query(call.id)
        code = call.data.split(":", 1)[1]
        if code not in i18n.LANGUAGES:
            return
        first_time = ctx.user.language is None
        ctx.set_language(code)
        bot.edit_message_text(
            ctx.t("🌐 Мова навчання: {name}", name=i18n.LANGUAGES[code]),
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
        )
        if first_time:  # onboarding goes on: which levels of words to learn
            _ask_levels(call.message.chat.id, origin="o")
        else:
            bot.send_message(call.message.chat.id, ctx.t("Готово ✅"), reply_markup=menu.keyboard())

    @bot.message_handler(commands=["language"])
    @guarded
    def handle_language(message):
        _ask_language(message.chat.id)

    # --- levels of new words (core/vocab/levels.py) --------------------------

    def _levels_text(origin: str) -> str:
        onboarding = origin == "o"
        counts = ctx.vocab_repo.count_base_words_by_level(ctx.user.id)
        lines = []
        for level in word_levels.LEVELS:
            total, learned = counts.get(level, (0, 0))
            lines.append(ctx.t("{level} — {name}: {total} слів, вивчено {learned}",
                               level=level, name=ctx.t(word_levels.LEVEL_NAMES[level]), total=total, learned=learned))
        text = ctx.t("🎚 Рівні слів\n\nПостав галочки біля рівнів англійської, слова яких давати тобі в нових пакетах:")
        text += "\n\n" + "\n".join(lines) + "\n\n"
        text += ctx.t("Ще не вивчені слова поточного пакета, які не підходять, одразу заміняться. Слова, які ти додаєш сам, потрапляють у пакети завжди.")
        if onboarding:
            text += "\n\n" + ctx.t("Не знаєш свій рівень — залиш усі: спершу підуть найчастіші слова з усієї бази. Змінити можна будь-коли: «🎚 Обрати рівні» в меню слів або «⚙️ Налаштування».")
        return text

    def _levels_markup(origin: str) -> types.InlineKeyboardMarkup:
        # where the picker was opened: "o" onboarding, "w" the words menu, "" settings
        suffix = f":{origin}" if origin else ""
        chosen = ctx.word_levels
        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(*[
            types.InlineKeyboardButton(
                f"{'✅' if level in chosen else '⬜'} {level} · {ctx.t(word_levels.LEVEL_NAMES[level])}",
                callback_data=f"lvl:t:{level}{suffix}")
            for level in word_levels.LEVELS
        ])
        markup.row(
            types.InlineKeyboardButton(ctx.t("Усі рівні"), callback_data=f"lvl:all{suffix}"),
            types.InlineKeyboardButton(ctx.t("Готово ✅"), callback_data=f"lvl:done{suffix}"),
        )
        return markup

    def _ask_levels(chat_id: int, origin: str = "") -> None:
        """Level picker (checkboxes): at the first /start right after the
        language, from the words menu while learning, and from
        "⚙️ Налаштування" / /levels at any time."""
        bot.send_message(chat_id, _levels_text(origin), reply_markup=_levels_markup(origin))

    @bot.callback_query_handler(func=lambda c: c.data.startswith("lvl:"))
    @guarded
    def handle_levels(call):
        parts = call.data.split(":")
        origin = parts[-1] if parts[-1] in ("o", "w") else ""
        action = parts[1]
        chat_id, message_id = call.message.chat.id, call.message.message_id
        if action == "done":
            bot.answer_callback_query(call.id)
            chosen = ctx.word_levels
            summary = ctx.t("усі") if chosen == word_levels.LEVELS else ", ".join(chosen)
            text = ctx.t("🎚 Рівні слів: {levels}", levels=summary)
            replaced = vocab_session.refit_pack_to_levels(ctx.vocab_repo, ctx.user.id)
            if replaced:
                text += "\n\n" + ctx.t("🔄 У поточному пакеті замінено слів: {n} — тепер нові слова з обраних рівнів.", n=replaced)
            bot.edit_message_text(text, chat_id=chat_id, message_id=message_id)
            if origin == "o":
                _show_menu(chat_id)
            elif origin == "w":
                menu.dispatch("today", chat_id)  # the (refitted) pack and the words menu again
            else:
                bot.send_message(chat_id, ctx.t("Готово ✅"), reply_markup=menu.keyboard())
            return
        if action == "all":
            new = word_levels.LEVELS
        elif action == "t" and len(parts) >= 3:
            new = word_levels.toggle(ctx.word_levels, parts[2])
            if new == ctx.word_levels:  # the last level stays on
                bot.answer_callback_query(call.id, ctx.t("Потрібен хоча б один рівень."), show_alert=True)
                return
        else:
            bot.answer_callback_query(call.id)
            return
        bot.answer_callback_query(call.id)
        if new == ctx.word_levels:
            return
        ctx.set_word_levels(new)
        bot.edit_message_text(_levels_text(origin), chat_id=chat_id, message_id=message_id,
                              reply_markup=_levels_markup(origin))

    @bot.message_handler(commands=["levels"])
    @guarded
    def handle_levels_command(message):
        _ask_levels(message.chat.id)

    def _show_settings(chat_id: int) -> None:
        bot.send_message(
            chat_id,
            ctx.t("⚙️ Налаштування: нагадування, мова навчання та рівні слів."),
            reply_markup=menu.keyboard(menu.SETTINGS_MENU),
        )

    # --- access to the bot (SPEC.md 4.3): the owner lets other people in ----

    def _is_owner() -> bool:
        return ctx.user.telegram_id == config.ALLOWED_TELEGRAM_USER_ID

    @bot.callback_query_handler(func=lambda c: c.data.startswith("access:"))
    @guarded
    def handle_access_decision(call):
        bot.answer_callback_query(call.id)
        if not _is_owner():
            return
        _, decision, raw_id = call.data.split(":", 2)
        telegram_id = int(raw_id)
        if decision == "allow":
            user_store.allow(ctx.db, telegram_id)
            text = ctx.t("✅ Доступ надано (id {id}).", id=telegram_id)
            try:
                bot.send_message(telegram_id, ACCESS_GRANTED_TEXT)
            except telebot.apihelper.ApiTelegramException:
                logger.exception("Could not tell user %s about the access", telegram_id)
        elif decision == "revoke":
            user_store.disallow(ctx.db, telegram_id)
            text = ctx.t("🚫 Доступ закрито (id {id}). Прогрес користувача збережено.", id=telegram_id)
        else:
            text = ctx.t("❌ Запит відхилено (id {id}).", id=telegram_id)
        bot.edit_message_text(text, chat_id=call.message.chat.id, message_id=call.message.message_id)

    @bot.message_handler(commands=["users"])
    @guarded
    def handle_users(message):
        """Owner only: who uses the bot, and closing someone's access."""
        if not _is_owner():
            return
        allowed = dict(user_store.allowed_list(ctx.db))
        lines = [ctx.t("👥 *Користувачі бота:*")]
        for user in user_store.list_users(ctx.db):
            learned = ctx.vocab_repo.count_learned(user.id)
            language = i18n.LANGUAGES.get(user.language or "", "—")
            lines.append(ctx.t("• id {id} · {language} · вивчено слів: {learned}",
                               id=user.telegram_id, language=language, learned=learned))
        markup = types.InlineKeyboardMarkup()
        for telegram_id, name in allowed.items():
            markup.add(types.InlineKeyboardButton(
                ctx.t("🚫 Закрити доступ: {name}", name=name or telegram_id),
                callback_data=f"access:revoke:{telegram_id}"))
        bot.send_message(message.chat.id, "\n".join(lines), parse_mode="Markdown",
                         reply_markup=markup if allowed else None)

    @bot.message_handler(commands=["help"])
    @guarded
    def handle_help(message):
        bot.send_message(message.chat.id, ctx.t(HELP_TEXT), parse_mode="Markdown")

    @bot.message_handler(commands=["stats"])
    @guarded
    def handle_stats(message):
        _show_stats(message.chat.id)

    def _show_stats(chat_id: int) -> None:
        bot.send_message(chat_id, _build_stats_text(ctx), parse_mode="Markdown")

    return {"menu": _show_menu, "stats": _show_stats, "settings": _show_settings, "language": _ask_language,
            "levels": _ask_levels, menu.WORDS_LEVELS_ACTION: lambda chat_id: _ask_levels(chat_id, origin="w")}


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
    actions.update(speaking.register(ctx))
    actions.update(terms.register(ctx))
    actions.update(reader.register(ctx))
    actions.update(rating.register(ctx))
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
    # Tokens and cost of every Claude call, same format as the owner's other projects.
    usage_log.configure(Path(config.DB_PATH).parent / "usage.jsonl")
    bot = telebot.TeleBot(config.TELEGRAM_BOT_TOKEN, parse_mode=None, disable_notification=True)
    ctx = build_context(bot, db_path=resolve_db_path())
    register_all_handlers(ctx)

    scheduler = NotificationScheduler(
        bot, lambda: user_store.list_users(ctx.db), ctx.notif_repo, ctx.vocab_repo, ctx.motivation_repo,
        ctx.rating_repo,
    )
    scheduler.start()

    if config.READER_API_PORT:
        from interfaces.http import reader_api

        reader_api.start(ctx.db, config.READER_API_HOST, config.READER_API_PORT)

    logger.info("Bot started (owner user_id=%s, telegram_id=%s)", ctx.owner.id, ctx.owner.telegram_id)
    bot.infinity_polling()


if __name__ == "__main__":
    main()
