"""Catalogue of the study modes offered for the daily word pack.

Pure metadata, no Telegram or DB code: `interfaces/telegram/handlers/vocab.py`
renders one button per entry (plus one per variant, for a mode that forks)
and maps each (mode key, variant key) to the function that actually runs it.
A mode without a runner there is answered with "ще в розробці", so a new mode
is added in two steps - append it here, then register its starter in the
handler - without touching the pack logic. Full description of every mode:
SPEC.md, section 6.2.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class StudyVariant:
    key: str
    title: str
    description: str


@dataclass(frozen=True)
class StudyMode:
    key: str
    emoji: str
    title: str
    description: str
    # A mode with variants asks which one to run before starting.
    variants: tuple[StudyVariant, ...] = ()

    @property
    def label(self) -> str:
        return f"{self.emoji} {self.title}"

    def get_variant(self, key: str) -> StudyVariant | None:
        return next((v for v in self.variants if v.key == key), None)


CARDS = "cards"
MATCH = "match"
TRANSLATE = "translate"
FILL_BLANK = "fill_blank"
WRITE_TEXT = "write_text"

CARDS_EN_UK = "en_uk"
CARDS_UK_EN = "uk_en"
FILL_BLANK_CHOICE = "choice"
FILL_BLANK_WRITE = "write"

STUDY_MODES: tuple[StudyMode, ...] = (
    StudyMode(
        CARDS,
        "🃏",
        "Картки",
        "показує слово, ти позначаєш «вивчив» / «ще ні»; наступне коло — лише з невивчених",
        variants=(
            StudyVariant(CARDS_EN_UK, "🇬🇧 Англійська → 🇺🇦 українська", "бачиш англійське слово, згадуєш переклад"),
            StudyVariant(CARDS_UK_EN, "🇺🇦 Українська → 🇬🇧 англійська", "бачиш переклад, згадуєш англійське слово"),
        ),
    ),
    StudyMode(MATCH, "🔗", "Пари", "з'єднуй англійські слова з українськими перекладами"),
    StudyMode(
        TRANSLATE,
        "✍️",
        "Переклад укр → англ",
        "бот показує слово українською, ти пишеш англійський переклад",
    ),
    StudyMode(
        FILL_BLANK,
        "🧩",
        "Речення з пропуском",
        "у реченні пропущено одне слово, яке треба вставити",
        variants=(
            StudyVariant(FILL_BLANK_CHOICE, "🔘 Вибрати з 3 варіантів", "правильне слово серед трьох запропонованих"),
            StudyVariant(FILL_BLANK_WRITE, "⌨️ Написати самому", "без варіантів, слово пишеш сам"),
        ),
    ),
    StudyMode(
        WRITE_TEXT,
        "🧱",
        "Текст зі словами",
        "пишеш коротку розповідь зі словами пакета, AI перевіряє й оцінює (розділ «📝 Письмо»)",
    ),
)


def get_mode(key: str) -> StudyMode | None:
    return next((m for m in STUDY_MODES if m.key == key), None)
