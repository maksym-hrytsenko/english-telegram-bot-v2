"""Dynamic bottom reply-keyboard menus, shared by every handler module.

There is no single static menu: each section defines its own set of buttons
(see `_MENUS`), and entering or leaving a section replaces the keyboard by
sending a message with `keyboard(<menu key>)` as its reply_markup - the main
menu after start / when leaving a section, the words menu (one button per
study mode) inside "Слова на день", and for a study mode with variants its own
menu (one button per variant, see `variants_menu`), and inside "✍️ Додати
слово" just the ways out of the mode; in grammar the section menu (programme /
list of topics / review) and, once a unit is open, the unit's menu (theory /
exercises / back); in "🎯 Тренування" the practice menu ("🎲 Грати мікс"
across the top, one button per task type under it) and, while a round is on,
just the ways out of it. A new section or mode that needs its own buttons is
one more entry in `_MENUS`.

Because a reply keyboard stays visible no matter what the bot is waiting for
(a button tap or free text), tapping any of its buttons must be able to
interrupt whatever flow is active and jump to the corresponding action - see
`navigation_action` and `dispatch`.
"""

from dataclasses import dataclass
from typing import Callable

from telebot import types

from core.common import i18n
from core.practice.modes import PRACTICE_MODES
from core.vocab.study_modes import STUDY_MODES

MAIN_MENU = "main"
SETTINGS_MENU = "settings"
WORDS_MENU = "words"
GRAMMAR_MENU = "grammar"
GRAMMAR_UNIT_MENU = "grammar_unit"
ADD_WORD_MENU = "add_word"
PRACTICE_MENU = "practice"
PRACTICE_RUN_MENU = "practice_run"
WRITING_MENU = "writing"
TERMS_MENU = "terms"
SPEAKING_MENU = "speaking"

BACK_TO_MAIN_LABEL = "🏠 Головне меню"
BACK_TO_WORDS_LABEL = "⬅️ До режимів слів"
BACK_TO_GRAMMAR_LABEL = "⬅️ До граматики"
BACK_TO_PRACTICE_LABEL = "⬅️ До тренування"
PRACTICE_MIX_LABEL = "🎲 Грати мікс"
PRACTICE_MIX_ACTION = "practice_mix"
PACK_LEARNED_LABEL = "✅ Пакет вивчено"
PACK_LEARNED_ACTION = "pack_learned"
WORDS_LEVELS_LABEL = "🎚 Обрати рівні"
WORDS_LEVELS_ACTION = "levels_words"
WRITING_TOPIC_LABEL = "📝 Текст на тему"
WRITING_PACK_LABEL = "🧱 Текст зі словами пакета"
WRITING_HISTORY_LABEL = "📈 Мої тексти"
TERMS_CARDS_LABEL = "🃏 Картки термінів"
TERMS_TRANSLATE_LABEL = "✍️ Переклад термінів"
TERMS_PROGRESS_LABEL = "📋 Прогрес термінів"
WRITING_TOPIC_ACTION = "writing_topic"
WRITING_PACK_ACTION = "writing_pack"
WRITING_HISTORY_ACTION = "writing_history"


def mode_action(mode_key: str, variant_key: str | None = None) -> str:
    action = f"mode:{mode_key}"
    return f"{action}:{variant_key}" if variant_key else action


def practice_action(mode_key: str) -> str:
    return f"practice:{mode_key}"


def variants_menu(mode_key: str) -> str:
    """Key of the menu that replaces the words menu once a mode with
    variants is opened: one button per variant + the way back."""
    return f"variants:{mode_key}"


@dataclass(frozen=True)
class _Menu:
    labels: dict[str, str]  # button label -> action key (see register_actions)
    columns: int = 1
    # Labels that take a whole row of their own; the rest fill `columns` per row in order.
    full_width: tuple[str, ...] = ()


_MENUS: dict[str, _Menu] = {
    MAIN_MENU: _Menu(
        {
            "📚 Слова на день": "today",
            "✍️ Додати слово": "add",
            "📖 Граматика": "grammar",
            "🎯 Тренування": "practice",
            "📝 Письмо": "writing",
            "🎙 Говоріння": "speaking",
            "💼 Терміни": "terms",
            "⚙️ Налаштування": "settings",
            "📊 Статистика": "stats",
            "🏆 Рейтинг": "rating",
        },
        columns=2,
    ),
    SETTINGS_MENU: _Menu(
        {
            "🔔 Нагадування": "notify",
            "🌐 Мова навчання": "language",
            "🎚 Рівні слів": "levels",
            "📖 Lexi Reader": "reader",
            BACK_TO_MAIN_LABEL: "menu",
        },
        columns=2,
    ),
    WORDS_MENU: _Menu(
        {
            **{mode.label: mode_action(mode.key) for mode in STUDY_MODES},
            PACK_LEARNED_LABEL: PACK_LEARNED_ACTION,
            WORDS_LEVELS_LABEL: WORDS_LEVELS_ACTION,
            BACK_TO_MAIN_LABEL: "menu",
        },
        columns=2,
    ),
    ADD_WORD_MENU: _Menu(
        {
            "📚 Слова на день": "today",
            BACK_TO_MAIN_LABEL: "menu",
        },
        columns=2,
    ),
    GRAMMAR_MENU: _Menu(
        {
            "▶️ Йти по програмі": "grammar_program",
            "📋 Список тем": "grammar_list",
            "🔁 Повторення": "grammar_review",
            BACK_TO_MAIN_LABEL: "menu",
        },
        columns=2,
    ),
    GRAMMAR_UNIT_MENU: _Menu(
        {
            "📘 Теорія": "grammar_theory",
            "✏️ Вправи": "grammar_exercises",
            BACK_TO_GRAMMAR_LABEL: "grammar",
            BACK_TO_MAIN_LABEL: "menu",
        },
        columns=2,
    ),
    PRACTICE_MENU: _Menu(
        {
            PRACTICE_MIX_LABEL: PRACTICE_MIX_ACTION,
            **{mode.label: practice_action(mode.key) for mode in PRACTICE_MODES},
            BACK_TO_MAIN_LABEL: "menu",
        },
        columns=2,
        full_width=(PRACTICE_MIX_LABEL, BACK_TO_MAIN_LABEL),
    ),
    WRITING_MENU: _Menu(
        {
            WRITING_TOPIC_LABEL: WRITING_TOPIC_ACTION,
            WRITING_PACK_LABEL: WRITING_PACK_ACTION,
            WRITING_HISTORY_LABEL: WRITING_HISTORY_ACTION,
            BACK_TO_MAIN_LABEL: "menu",
        },
        columns=2,
    ),
    TERMS_MENU: _Menu(
        {
            TERMS_CARDS_LABEL: "terms_cards",
            TERMS_TRANSLATE_LABEL: "terms_translate",
            TERMS_PROGRESS_LABEL: "terms_progress",
            BACK_TO_MAIN_LABEL: "menu",
        },
        columns=2,
    ),
    SPEAKING_MENU: _Menu({BACK_TO_MAIN_LABEL: "menu"}),
    PRACTICE_RUN_MENU: _Menu(
        {
            BACK_TO_PRACTICE_LABEL: "practice",
            BACK_TO_MAIN_LABEL: "menu",
        },
        columns=2,
    ),
    **{
        variants_menu(mode.key): _Menu(
            {
                **{variant.title: mode_action(mode.key, variant.key) for variant in mode.variants},
                BACK_TO_WORDS_LABEL: "words",
                BACK_TO_MAIN_LABEL: "menu",
            },
        )
        for mode in STUDY_MODES
        if mode.variants
    },
}

MENU_HINT = "\n\n(або обери пункт з меню внизу)"


def hint() -> str:
    """MENU_HINT in the user's language."""
    return i18n.t(MENU_HINT)

_actions: dict[str, Callable[[int], None]] = {}
def label(text: str, lang: str | None = None) -> str:
    """A button label in the user's language (labels are written in Ukrainian)."""
    return i18n.tr(text, lang or i18n.current_language())
_navigation_hooks: dict[str, Callable[[str, int], None]] = {}


def register_actions(actions: dict[str, Callable[[int], None]]) -> None:
    _actions.update(actions)


def on_navigation(name: str, hook: Callable[[str, int], None]) -> None:
    """`hook(action, chat_id)` runs before every menu action - for a section
    that has to wind something down when the user leaves it through the menu
    (e.g. the blitz timer in "🎯 Тренування"). One hook per `name`: registering
    again replaces it, like `register_actions`."""
    _navigation_hooks[name] = hook


def dispatch(action: str, chat_id: int) -> bool:
    handler = _actions.get(action)
    if handler is None:
        return False
    for hook in _navigation_hooks.values():
        hook(action, chat_id)
    handler(chat_id)
    return True


def navigation_action(text: str | None) -> str | None:
    """If `text` is a button label of ANY menu (or /menu), return the action
    key to jump to - used by every free-text step so a menu tap can interrupt
    whatever it was waiting for. Labels of all menus count, so a tap on a
    keyboard that is still on screen from an earlier section keeps working."""
    if not text:
        return None
    stripped = text.strip()
    for menu in _MENUS.values():
        if stripped in menu.labels:
            return menu.labels[stripped]
        for source, action in menu.labels.items():  # a label in any language counts
            if any(i18n.tr(source, lang) == stripped for lang in i18n.LANGUAGES):
                return action
    if stripped.lower() in ("/menu", "меню"):
        return "menu"
    return None


def keyboard(menu_key: str = MAIN_MENU) -> types.ReplyKeyboardMarkup:
    menu = _MENUS[menu_key]
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    row: list[str] = []
    for source in menu.labels:
        text = label(source)
        if source in menu.full_width:
            if row:
                markup.row(*row)
                row = []
            markup.row(text)
            continue
        row.append(text)
        if len(row) == menu.columns:
            markup.row(*row)
            row = []
    if row:
        markup.row(*row)
    return markup
