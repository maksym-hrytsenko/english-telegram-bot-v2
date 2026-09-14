from telebot import types


def progress_bar(current: int, total: int, width: int = 10) -> str:
    if total <= 0:
        return ""
    filled = round(width * current / total)
    filled = max(0, min(width, filled))
    return "▓" * filled + "░" * (width - filled) + f" {current}/{total}"


def flashcard_keyboard(index: int, revealed: bool) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    if not revealed:
        markup.add(types.InlineKeyboardButton("Показати переклад", callback_data=f"v:fc:show:{index}"))
    else:
        markup.row(
            types.InlineKeyboardButton("🔊 Озвучити", callback_data=f"v:fc:say:{index}"),
            types.InlineKeyboardButton("Далі →", callback_data=f"v:fc:next:{index}"),
        )
    return markup


def options_keyboard(prefix: str, index: int, options: list[str]) -> types.InlineKeyboardMarkup:
    """Generic multiple-choice keyboard shared by vocab MC, grammar MC and
    the game's quick round. `prefix` picks which handler module's callback
    routing catches the tap, e.g. "v:mc", "g:mc", "gm:qr"."""
    markup = types.InlineKeyboardMarkup()
    for i, option in enumerate(options):
        markup.add(types.InlineKeyboardButton(option, callback_data=f"{prefix}:{index}:{i}"))
    return markup


def single_button(text: str, callback_data: str) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(text, callback_data=callback_data))
    return markup


def buttons_row(buttons: list[tuple[str, str]]) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    markup.add(*[types.InlineKeyboardButton(text, callback_data=data) for text, data in buttons])
    return markup
