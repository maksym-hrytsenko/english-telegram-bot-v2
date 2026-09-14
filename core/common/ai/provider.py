from dataclasses import dataclass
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
    def check_sentence(self, sentence: str, target_words: list[str]) -> Feedback: ...
    def translate(self, word: str) -> str: ...

    # граматика
    def explain_grammar_rule(self, topic: str) -> RuleExplanation: ...
    def generate_grammar_exercise(self, topic: str, exercise_type: str) -> Exercise: ...
    def check_grammar_answer(self, exercise: Exercise, answer: str) -> Feedback: ...

    # тренування (швидкі вправи)
    def generate_word_clue(self, word: str) -> str: ...
    def generate_fill_blank_sentence(self, word: str) -> str: ...
