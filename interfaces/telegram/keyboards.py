from core.common.i18n import t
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
        markup.add(types.InlineKeyboardButton(t('Показати переклад'), callback_data=f"v:fc:show:{index}"))
    else:
        markup.row(
            types.InlineKeyboardButton(t('🔊 Озвучити'), callback_data=f"v:fc:say:{index}"),
            types.InlineKeyboardButton(t('Далі →'), callback_data=f"v:fc:next:{index}"),
        )
    return markup


def options_keyboard(prefix: str, index: int, options: list[str]) -> types.InlineKeyboardMarkup:
    """Generic multiple-choice keyboard shared by vocab MC and the game's
    quick round. `prefix` picks which handler module's callback routing
    catches the tap, e.g. "v:mc", "gm:qr"."""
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


NOTE_LABEL = '💡 Різниця'


def note_button(word_id: int) -> types.InlineKeyboardButton:
    return types.InlineKeyboardButton(t(NOTE_LABEL), callback_data=f"v:note:{word_id}")


def answer_feedback_keyboard(autocorrect_data: str | None, note_word_id: int | None) -> types.InlineKeyboardMarkup | None:
    """Under a wrong answer: "це автокорекція" and/or "💡 Різниця"."""
    if autocorrect_data is None and note_word_id is None:
        return None
    markup = types.InlineKeyboardMarkup()
    if autocorrect_data is not None:
        markup.add(types.InlineKeyboardButton(t('✏️ Це автокорекція — зарахувати'), callback_data=autocorrect_data))
    if note_word_id is not None:
        markup.add(note_button(note_word_id))
    return markup


def cards_keyboard(word_id: int, revealed: bool, show_audio: bool, has_note: bool = False) -> types.InlineKeyboardMarkup:
    """`show_audio` reflects whether English text is currently on screen:
    before reveal only in the en_uk direction (English is the front side),
    after reveal always (both sides are shown)."""
    markup = types.InlineKeyboardMarkup()
    if not revealed:
        if show_audio:
            markup.add(types.InlineKeyboardButton(t('🔊 Озвучити'), callback_data=f"v:cards:say:{word_id}"))
        markup.add(types.InlineKeyboardButton(t('Показати'), callback_data=f"v:cards:show:{word_id}"))
    else:
        if show_audio:
            markup.add(types.InlineKeyboardButton(t('🔊 Озвучити'), callback_data=f"v:cards:say:{word_id}"))
        if has_note:
            markup.add(note_button(word_id))
        markup.row(
            types.InlineKeyboardButton(t('✅ Вивчив'), callback_data=f"v:cards:know:{word_id}"),
            types.InlineKeyboardButton(t('🔁 Ще ні'), callback_data=f"v:cards:again:{word_id}"),
        )
    return markup


def match_keyboard(cells: list[tuple[tuple[str, str], tuple[str, str]]]) -> types.InlineKeyboardMarkup:
    """"Пари": one row per slot, (left button, right button), each given as
    (text, callback_data)."""
    markup = types.InlineKeyboardMarkup()
    for (left_text, left_data), (right_text, right_data) in cells:
        markup.row(
            types.InlineKeyboardButton(left_text, callback_data=left_data),
            types.InlineKeyboardButton(right_text, callback_data=right_data),
        )
    return markup


def cards_undo_keyboard(word_id: int, learned: bool) -> types.InlineKeyboardMarkup:
    """The one button left on the last answered card: flips its answer."""
    label = t('↩️ Змінити на «Ще ні»') if learned else t('↩️ Змінити на «Вивчив»')
    return single_button(label, f"v:cards:undo:{word_id}")


def cards_round_summary_keyboard(has_remaining: bool) -> types.InlineKeyboardMarkup:
    buttons = [(t('Завершити'), "v:cards:done")]
    if has_remaining:
        buttons.insert(0, (t('Ще коло'), "v:cards:round"))
    return buttons_row(buttons)


def fill_blank_keyboard(
    word_id: int, sentence_id: int, options: list[str] | None, show_translation: bool
) -> types.InlineKeyboardMarkup:
    """Buttons under a fill-the-blank sentence (SPEC.md 6.2 #4): the whole
    sentence's translation (until it has been shown), the answer options in
    the `choice` variant, "не знаю". Options are referred to by position.
    No "finish" button on every sentence (too easy to hit by accident): the
    run ends by itself with a summary; the bottom menu is the way out."""
    markup = types.InlineKeyboardMarkup()
    if show_translation:
        markup.add(types.InlineKeyboardButton(t('🇺🇦 Переклад речення'), callback_data=f"v:fb:tr:{sentence_id}"))
    for i, option in enumerate(options or []):
        markup.add(types.InlineKeyboardButton(option, callback_data=f"v:fb:pick:{word_id}:{i}"))
    markup.add(types.InlineKeyboardButton(t('🤷 Не знаю'), callback_data=f"v:fb:skip:{word_id}"))
    return markup


def add_word_suggestions_keyboard(words: list[str]) -> types.InlineKeyboardMarkup:
    """"Можливо, ви мали на увазі" in the add-word mode; a suggestion is
    referred to by position (a phrase could overflow callback_data)."""
    markup = types.InlineKeyboardMarkup()
    for i, word in enumerate(words):
        markup.add(types.InlineKeyboardButton(word, callback_data=f"v:add:pick:{i}"))
    return markup
