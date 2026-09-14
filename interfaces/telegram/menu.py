"""Persistent bottom reply-keyboard menu, shared by every handler module.

Because this keyboard stays visible on screen no matter what the bot is
currently waiting for (a button tap or free text), tapping any of its
buttons must be able to interrupt whatever flow is active and jump straight
to the corresponding module - see `navigation_action` and `dispatch`.
"""

from typing import Callable

from telebot import types

MENU_LABELS: dict[str, str] = {
    "📚 Сьогодні": "today",
    "✍️ Додати слово": "add",
    "📖 Граматика": "grammar",
    "🎯 Тренування": "practice",
    "🔔 Нагадування": "notify",
    "📊 Статистика": "stats",
}

MENU_HINT = "\n\n(або обери пункт з меню внизу)"

_actions: dict[str, Callable[[int], None]] = {}


def register_actions(actions: dict[str, Callable[[int], None]]) -> None:
    _actions.update(actions)


def dispatch(action: str, chat_id: int) -> bool:
    handler = _actions.get(action)
    if handler is None:
        return False
    handler(chat_id)
    return True


def navigation_action(text: str | None) -> str | None:
    """If `text` is a menu button label or /menu, return the action key to
    jump to - used by every free-text step so the persistent menu can
    interrupt whatever it was waiting for."""
    if not text:
        return None
    stripped = text.strip()
    if stripped in MENU_LABELS:
        return MENU_LABELS[stripped]
    if stripped.lower() in ("/menu", "меню"):
        return "menu"
    return None


def keyboard() -> types.ReplyKeyboardMarkup:
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    labels = list(MENU_LABELS.keys())
    for i in range(0, len(labels), 2):
        markup.row(*labels[i : i + 2])
    return markup
