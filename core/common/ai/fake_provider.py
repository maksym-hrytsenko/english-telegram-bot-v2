from core.common.ai.provider import Exercise, Feedback, RuleExplanation


class FakeProvider:
    """Deterministic offline stand-in for LLMProvider — no network calls.

    Used by the automated test suite and as the bot's provider in test mode
    (no ANTHROPIC_API_KEY configured yet), so the whole conversation flow can
    be exercised end-to-end before the real Claude API key exists.
    """

    def generate_example(self, word: str, translation: str) -> str:
        return f"This is an example sentence with the word '{word}'."

    def generate_reading_text(self, words: list[str]) -> str:
        return "A short test story that uses: " + ", ".join(words) + "."

    def check_sentence(self, sentence: str, target_words: list[str]) -> Feedback:
        lowered = sentence.lower()
        ok = all(w.lower() in lowered for w in target_words)
        message = "Виглядає добре!" if ok else "Спробуй використати всі задані слова."
        return Feedback(correct=ok, message=message)

    def translate(self, word: str) -> str:
        return f"переклад: {word}"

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

    def generate_word_clue(self, word: str) -> str:
        return f"[test mode] a hint pointing at: {word[0]}..."

    def generate_fill_blank_sentence(self, word: str) -> str:
        return f"[test mode] This is a ___ sentence for testing '{word}'."
