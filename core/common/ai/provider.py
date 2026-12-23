from dataclasses import dataclass, field
from typing import Protocol


class AIGenerationError(Exception):
    """Raised when an LLMProvider call fails (timeout, API error, bad output).

    Handlers catch this at the call site and show the user a friendly
    "спробуй ще раз за хвилину" message instead of crashing.
    """


@dataclass
class Feedback:
    correct: bool
    message: str


@dataclass
class RuleExplanation:
    rule_text: str
    examples: str


@dataclass
class FillBlankSentence:
    sentence: str  # exactly one "___"
    answer: str  # the word in the form the blank needs ("went" for "go")
    translation: str  # the whole sentence in Ukrainian
    translations: dict[str, str] = field(default_factory=dict)  # other languages: {"ru": "..."}


@dataclass
class WordMaterial:
    """What a newly added word gets in one AI request: its fill-blank
    sentences and - only for a word that is easy to confuse with another -
    a short note on when to use it (else None)."""

    sentences: list[FillBlankSentence]
    usage_note: str | None = None  # Ukrainian
    usage_note_translations: dict[str, str] = field(default_factory=dict)  # other languages


WORD_OK = "ok"  # a real English word/phrase, spelled correctly
WORD_TYPO = "typo"  # looks like a misspelled English word
WORD_UNKNOWN = "unknown"  # gibberish / not an English word


@dataclass
class WordSuggestion:
    word: str
    translation: str  # Ukrainian
    translations: dict[str, str] = field(default_factory=dict)  # other languages


@dataclass
class WordCheck:
    """Result of checking what the user typed in "✍️ Додати слово"."""

    status: str  # WORD_OK | WORD_TYPO | WORD_UNKNOWN
    word: str = ""  # WORD_OK: the correct spelling to store
    translation: str = ""  # WORD_OK, Ukrainian
    translations: dict[str, str] = field(default_factory=dict)  # WORD_OK, other languages: {"ru": "..."}
    suggestions: list[WordSuggestion] | None = None  # WORD_TYPO: likely intended words


@dataclass
class Exercise:
    exercise_type: str  # 'fill_blank' | 'multiple_choice' | 'error_correction' | 'transform'
    prompt: str
    correct_answer: str | None = None  # fill_blank
    options: list[str] | None = None  # multiple_choice
    correct_index: int | None = None  # multiple_choice


class LLMProvider(Protocol):
    # слова
    def generate_example(self, word: str, translation: str) -> str: ...
    def generate_reading_text(self, words: list[str]) -> str: ...
    def check_sentence(self, sentence: str, target_words: list[str], lang: str = "uk") -> Feedback: ...
    def translate(self, word: str) -> str: ...
    # {"uk": ..., "ru": ...} - the word in every supported language (core/common/i18n.py)
    def translate_all(self, word: str) -> dict[str, str]: ...
    def check_word(self, text: str) -> WordCheck: ...

    # граматика
    def explain_grammar_rule(self, topic: str) -> RuleExplanation: ...
    def generate_grammar_exercise(self, topic: str, exercise_type: str) -> Exercise: ...
    def check_grammar_answer(self, exercise: Exercise, answer: str) -> Feedback: ...

    # речення з пропуском (слова на день)
    # `avoid` - the word's existing sentences; the new one must differ from them
    def generate_fill_blank_sentence(
        self, word: str, translation: str, avoid: list[str] | None = None
    ) -> FillBlankSentence: ...
    def generate_fill_blank_sentences(self, word: str, translation: str, count: int) -> list[FillBlankSentence]: ...
    def generate_word_material(self, word: str, translation: str, count: int) -> WordMaterial: ...

    # письмо: оцінка тексту користувача (core/writing/models.py)
    def review_writing(self, text: str, task: "WritingTask", lang: str = "uk") -> "WritingReview": ...
    # говоріння: розбір сказаного голосом (core/speech/models.py)
    def review_speech(self, text: str, spoken: bool, lang: str = "uk") -> "SpeechReview": ...

    # тренування: `count` нових завдань типу `mode` у форматі content/practice/README.md;
    # `examples` - зразки з файлу (формат і якість), `avoid` - що вже є (не повторювати).
    # Сирі dict-и: перевіряє їх core/practice/content.py.
    def generate_practice_tasks(self, mode: str, examples: list[dict], avoid: list[str], count: int) -> list[dict]: ...
