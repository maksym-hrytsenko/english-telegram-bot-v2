"""Catalogue of the task types of "🎯 Тренування" (SPEC.md 8).

Pure metadata, no Telegram or DB code. The order here is the order of the
buttons in the practice menu (two per row, under "🎲 Грати мікс") and of the
checklist in the mix. Six types draw their tasks from content/practice/
<key>.json (then from AI once the file is used up, see core/practice/pool.py);
the other two are built from the rest: the blitz has its own file of quick
questions but runs against a timer, and "Робота над помилками" replays tasks
of any type the user got wrong.
"""

from dataclasses import dataclass

BUILD = "build"
DICTATION = "dictation"
FIND_ERROR = "find_error"
DEFINITION = "definition"
COLLOCATION = "collocation"
DIALOGUE = "dialogue"
BLITZ = "blitz"
MISTAKES = "mistakes"


@dataclass(frozen=True)
class PracticeMode:
    key: str
    emoji: str
    title: str
    description: str
    # Tasks come from content/practice/<key>.json (+ AI once it is used up).
    has_content: bool = True

    @property
    def label(self) -> str:
        return f"{self.emoji} {self.title}"


PRACTICE_MODES: tuple[PracticeMode, ...] = (
    PracticeMode(BUILD, "🧱", "Збери речення", "склади англійське речення зі слів-кнопок; серед них є зайві"),
    PracticeMode(DICTATION, "🎧", "Диктант", "прослухай речення й напиши його англійською"),
    PracticeMode(FIND_ERROR, "🔍", "Знайди помилку", "натисни слово з помилкою, потім обери, як правильно"),
    PracticeMode(DEFINITION, "💡", "Слово за визначенням", "визначення англійською — обери слово, без перекладу"),
    PracticeMode(COLLOCATION, "🤝", "Колокації", "яке слово природно стоїть у цьому словосполученні"),
    PracticeMode(DIALOGUE, "💬", "Заверши діалог", "обери найдоречнішу репліку в розмовній ситуації"),
    PracticeMode(BLITZ, "⚡", "Бліц 60 секунд", "якомога більше швидких питань за хвилину; серія дає множник"),
    PracticeMode(
        MISTAKES,
        "🔁",
        "Робота над помилками",
        "лише завдання, де ти помилився; завдання йде зі списку після 2 правильних відповідей поспіль",
        has_content=False,
    ),
)

CONTENT_MODE_KEYS: tuple[str, ...] = tuple(m.key for m in PRACTICE_MODES if m.has_content)


def get_mode(key: str) -> PracticeMode | None:
    return next((m for m in PRACTICE_MODES if m.key == key), None)
