import re

from core.common.ai.provider import WORD_OK, WORD_UNKNOWN, Exercise, Feedback, FillBlankSentence, RuleExplanation, WordCheck


class FakeProvider:
    """Deterministic offline stand-in for LLMProvider — no network calls.

    Used by the automated test suite and as the bot's provider in test mode
    (no ANTHROPIC_API_KEY configured yet), so the whole conversation flow can
    be exercised end-to-end before the real Claude API key exists.
    """

    # Lets callers avoid persisting its placeholder output as real content.
    is_fake = True

    def generate_example(self, word: str, translation: str) -> str:
        return f"This is an example sentence with the word '{word}'."

    def review_writing(self, text, task, lang="uk"):
        from core.writing.analysis import is_used
        from core.writing.models import WordUsage, WritingError, WritingReview

        return WritingReview(
            scores={"task": 4, "grammar": 3, "vocabulary": 4, "coherence": 4},
            level="B1",
            summary="[test mode] Неплохой текст." if lang == "ru" else "[test mode] Непоганий текст.",
            errors=[WritingError("[test mode] fragment", "[test mode] correction", "[test mode] пояснення")],
            word_usage=[WordUsage(w, is_used(w, text), is_used(w, text)) for w in task.target_words],
            corrected_text="[test mode] " + text,
        )

    def review_speech(self, text, spoken, lang="uk"):
        from core.speech.models import SpeechReview
        from core.writing.models import WritingError

        return SpeechReview(
            summary="[test mode] Непогано сказано." if lang != "ru" else "[test mode] Неплохо сказано.",
            errors=[WritingError("[test mode] fragment", "[test mode] correction", "[test mode] пояснення")],
            natural="[test mode] " + text,
        )

    def generate_reading_text(self, words: list[str]) -> str:
        return "A short test story that uses: " + ", ".join(words) + "."

    def check_sentence(self, sentence: str, target_words: list[str], lang: str = "uk") -> Feedback:
        lowered = sentence.lower()
        ok = all(w.lower() in lowered for w in target_words)
        message = "Виглядає добре!" if ok else "Спробуй використати всі задані слова."
        return Feedback(correct=ok, message=message)

    def translate(self, word: str) -> str:
        return f"переклад: {word}"

    def translate_all(self, word: str) -> dict[str, str]:
        return {"uk": f"переклад: {word}", "ru": f"перевод: {word}"}

    def check_word(self, text: str) -> WordCheck:
        """Latin letters with at least one vowel pass as a correct word;
        anything else is "not a word". Never reports a typo (tests stub that)."""
        word = " ".join(text.strip().lower().split())
        if not re.fullmatch(r"[a-z]+(?:[ '-][a-z]+)*", word) or not re.search(r"[aeiouy]", word):
            return WordCheck(status=WORD_UNKNOWN)
        return WordCheck(
            status=WORD_OK, word=word, translation=f"переклад: {word}", translations={"ru": f"перевод: {word}"}
        )

    def explain_grammar_rule(self, topic: str) -> RuleExplanation:
        return RuleExplanation(
            rule_text=f"[test mode] Правило для теми '{topic}'.",
            examples="Example sentence one.\nExample sentence two.",
        )

    def generate_grammar_exercise(self, topic: str, exercise_type: str) -> Exercise:
        if exercise_type == "multiple_choice":
            return Exercise(
                exercise_type=exercise_type,
                prompt=f"[test mode] Choose the correct option for: {topic}",
                options=["correct", "wrong one", "wrong two", "wrong three"],
                correct_index=0,
            )
        if exercise_type == "fill_blank":
            return Exercise(
                exercise_type=exercise_type,
                prompt=f"[test mode] Fill the blank for {topic}: I ___ here.",
                correct_answer="am",
            )
        return Exercise(
            exercise_type=exercise_type,
            prompt=f"[test mode] {exercise_type} task for topic: {topic}",
        )

    def check_grammar_answer(self, exercise: Exercise, answer: str) -> Feedback:
        ok = bool(answer.strip())
        return Feedback(correct=ok, message="OK" if ok else "Порожня відповідь.")

    def generate_fill_blank_sentence(
        self, word: str, translation: str, avoid: list[str] | None = None
    ) -> FillBlankSentence:
        return FillBlankSentence(
            sentence="[test mode] This is a ___ sentence.",
            answer=word,
            translation=f"[test mode] Це речення зі словом «{translation}».",
            translations={"ru": f"[test mode] Это предложение со словом «{word}»."},
        )

    def generate_fill_blank_sentences(self, word: str, translation: str, count: int) -> list[FillBlankSentence]:
        return [
            FillBlankSentence(
                sentence=f"[test mode] Sentence {i} with a ___.",
                answer=word,
                translation=f"[test mode] Речення {i} зі словом «{translation}».",
                translations={"ru": f"[test mode] Предложение {i} со словом «{word}»."},
            )
            for i in range(1, count + 1)
        ]

    def generate_word_material(self, word: str, translation: str, count: int):
        from core.common.ai.provider import WordMaterial

        return WordMaterial(sentences=self.generate_fill_blank_sentences(word, translation, count), usage_note=None)

    def generate_practice_tasks(self, mode: str, examples: list[dict], avoid: list[str], count: int) -> list[dict]:
        """Valid placeholder tasks of every practice type, numbered so they
        differ, with a Russian version of their Ukrainian fields."""
        tasks = []
        for n in range(1, count + 1):
            task = _FAKE_PRACTICE_TASKS[mode](n)
            ru = {f: f"[ru] {task[f]}" for f in ("uk", "explanation", "situation") if f in task}
            if ru:
                task["translations"] = {"ru": ru}
            tasks.append(task)
        return tasks


_NUMBERS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


def _n(n: int) -> str:
    return _NUMBERS[(n - 1) % len(_NUMBERS)] + ("" if n <= len(_NUMBERS) else str(n))


_FAKE_PRACTICE_TASKS = {
    "build": lambda n: {"uk": f"[test mode] Речення {n}.", "en": f"This is test sentence {_n(n)}.", "extra": ["are"]},
    "dictation": lambda n: {"en": f"This is test dictation {_n(n)}.", "uk": f"[test mode] Диктант {n}."},
    "find_error": lambda n: {
        "sentence": f"She go to test {_n(n)} every day.",
        "error": "go",
        "options": ["goes", "going", "gone"],
        "answer": "goes",
        "explanation": "[test mode] he/she/it + -s.",
        "uk": f"[test mode] Вона ходить на тест {n} щодня.",
    },
    "definition": lambda n: {
        "definition": f"[test mode] definition number {n}",
        "options": ["alpha", "beta", "gamma", "delta"],
        "answer": "alpha",
        "uk": "альфа",
    },
    "collocation": lambda n: {
        "sentence": f"[test mode {n}] Please ___ a decision.",
        "options": ["make", "do", "take", "have"],
        "answer": "make",
        "phrase": f"make a decision {n}",
        "uk": "ухвалити рішення",
    },
    "dialogue": lambda n: {
        "situation": f"[test mode] Ситуація {n}",
        "lines": ["Anna: How are you?", "You: ___"],
        "options": ["Fine, thanks!", "Yes, I am.", "It is Monday."],
        "answer": "Fine, thanks!",
        "explanation": "[test mode] Звичайна відповідь.",
    },
    "blitz": lambda n: {"q": f"[test mode] question {n}", "options": ["a", "b", "c", "d"], "answer": "a"},
}
