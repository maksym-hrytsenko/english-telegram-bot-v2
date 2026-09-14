import json
import logging

import anthropic

import config
from core.common.ai.provider import AIGenerationError, Exercise, Feedback, RuleExplanation

logger = logging.getLogger(__name__)

_GRAMMAR_EXERCISE_INSTRUCTIONS = {
    "fill_blank": (
        'Створи речення з пропуском "___" на цю граматичну тему. Відповідай JSON: '
        '{"prompt": "речення з ___", "correct_answer": "правильне слово чи фраза"}'
    ),
    "multiple_choice": (
        "Створи запитання з 4 варіантами відповіді на цю граматичну тему. "
        'Відповідай JSON: {"prompt": "запитання або речення з пропуском", '
        '"options": ["варіант1", "варіант2", "варіант3", "варіант4"], '
        '"correct_index": 0}'
    ),
    "error_correction": (
        "Створи речення з ОДНІЄЮ граматичною помилкою на цю тему, яку учень має "
        'знайти й виправити. Відповідай JSON: {"prompt": "речення з помилкою"}'
    ),
    "transform": (
        "Сформулюй завдання переписати/трансформувати речення відповідно до теми "
        "(наприклад: змінити час, перетворити на пасивний стан, тощо), чітко "
        'вказавши, що саме зробити, і дай вихідне речення. Відповідай JSON: '
        '{"prompt": "інструкція + вихідне речення"}'
    ),
}


class ClaudeProvider:
    def __init__(self, api_key: str | None = None, model: str | None = None):
        self._client = anthropic.Anthropic(api_key=api_key or config.ANTHROPIC_API_KEY)
        self._model = model or config.LLM_MODEL

    def _complete(self, system: str, user: str, max_tokens: int = 1024) -> str:
        try:
            response = self._client.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
        except Exception:
            logger.exception("Claude API call failed")
            raise AIGenerationError("AI request failed")

        text = "".join(
            block.text for block in response.content if getattr(block, "type", None) == "text"
        ).strip()
        if not text:
            logger.error("Claude API returned an empty response")
            raise AIGenerationError("AI returned an empty response")
        return text

    def _complete_json(self, system: str, user: str, max_tokens: int = 1024) -> dict:
        text = self._complete(
            system + "\n\nВідповідай ЛИШЕ JSON-об'єктом, без markdown-огорожі, без пояснень навколо.",
            user,
            max_tokens=max_tokens,
        )
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:]
            cleaned = cleaned.strip()
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            logger.error("Claude API returned invalid JSON: %r", text)
            raise AIGenerationError("AI returned invalid JSON")

    # --- слова -----------------------------------------------------------

    def generate_example(self, word: str, translation: str) -> str:
        return self._complete(
            system=(
                "Ти — асистент для вивчення англійської мови. Створюєш одне коротке "
                "природне приклад-речення англійською для заданого слова, щоб "
                "проілюструвати його вживання. Тільки саме речення, без перекладу, "
                "без лапок навколо, без пояснень."
            ),
            user=f"Слово: {word} (переклад: {translation}).",
            max_tokens=150,
        )

    def generate_reading_text(self, words: list[str]) -> str:
        word_list = ", ".join(words)
        return self._complete(
            system=(
                "Ти — асистент для вивчення англійської мови. Пишеш короткий "
                "зв'язний текст англійською (150-250 слів) рівня intermediate, який "
                "природно використовує ВСІ надані слова (граматичну форму можна "
                "змінювати). Без заголовку, без перекладу — тільки сам текст."
            ),
            user=f"Слова для тексту: {word_list}",
            max_tokens=600,
        )

    def check_sentence(self, sentence: str, target_words: list[str]) -> Feedback:
        word_list = ", ".join(target_words)
        data = self._complete_json(
            system=(
                "Ти — вчитель англійської. Перевіряєш речення учня: чи воно "
                "граматично коректне і чи доречно використовує задані слова (форми "
                'слів можуть відрізнятись від початкових — це нормально). Відповідай '
                'JSON: {"correct": true|false, "message": "короткий фідбек '
                'українською по суті, 1-2 речення"}'
            ),
            user=f"Слова, які мають бути використані: {word_list}\nРечення учня: {sentence}",
            max_tokens=300,
        )
        return Feedback(correct=bool(data.get("correct")), message=str(data.get("message", "")))

    def translate(self, word: str) -> str:
        return self._complete(
            system=(
                "Ти — перекладач англійська-українська. У відповідь дай ЛИШЕ "
                "короткий український переклад слова чи фрази, без пояснень і "
                "лапок. Якщо є кілька важливих значень — перелічи через кому "
                "(не більше 2-3)."
            ),
            user=word,
            max_tokens=60,
        )

    # --- граматика ---------------------------------------------------------

    def explain_grammar_rule(self, topic: str) -> RuleExplanation:
        data = self._complete_json(
            system=(
                "Ти — вчитель англійської граматики. Пояснюєш граматичну тему "
                'українською мовою стисло й зрозуміло. Відповідай JSON: '
                '{"rule_text": "пояснення правила українською, 3-8 речень", '
                '"examples": "3-5 прикладів англійською з коротким перекладом, '
                'кожен приклад на новому рядку"}'
            ),
            user=f"Граматична тема: {topic}",
            max_tokens=800,
        )
        return RuleExplanation(
            rule_text=str(data.get("rule_text", "")),
            examples=str(data.get("examples", "")),
        )

    def generate_grammar_exercise(self, topic: str, exercise_type: str) -> Exercise:
        instruction = _GRAMMAR_EXERCISE_INSTRUCTIONS[exercise_type]
        data = self._complete_json(
            system=(
                "Ти — вчитель англійської граматики, створюєш конкретну вправу "
                f"(не переказ правила) на задану тему. {instruction}"
            ),
            user=f"Тема: {topic}",
            max_tokens=400,
        )
        options = data.get("options")
        return Exercise(
            exercise_type=exercise_type,
            prompt=str(data.get("prompt", "")),
            correct_answer=data.get("correct_answer"),
            options=[str(o) for o in options] if options else None,
            correct_index=data.get("correct_index"),
        )

    def check_grammar_answer(self, exercise: Exercise, answer: str) -> Feedback:
        data = self._complete_json(
            system=(
                "Ти — вчитель англійської граматики. Перевіряєш відповідь учня на "
                'вправу. Відповідай JSON: {"correct": true|false, "message": '
                '"короткий фідбек українською з поясненням, 1-3 речення"}'
            ),
            user=f"Завдання: {exercise.prompt}\nВідповідь учня: {answer}",
            max_tokens=300,
        )
        return Feedback(correct=bool(data.get("correct")), message=str(data.get("message", "")))

    # --- тренування (швидкі вправи) -----------------------------------

    def generate_word_clue(self, word: str) -> str:
        return self._complete(
            system=(
                "Ти ведеш гру 'вгадай слово'. Даєш одну коротку підказку до "
                "англійського слова — визначення англійською АБО кілька emoji, які "
                "натякають на значення, БЕЗ використання самого слова чи його форм. "
                "Без пояснень, тільки підказка."
            ),
            user=f"Слово: {word}",
            max_tokens=100,
        )

    def generate_fill_blank_sentence(self, word: str) -> str:
        return self._complete(
            system=(
                "Створюєш одне природне речення англійською для вправи 'встав "
                "слово'. Речення має використовувати задане слово (форму можна "
                'змінювати), але замість самого слова постав рівно один пропуск '
                '"___". Тільки саме речення з пропуском, без перекладу і пояснень.'
            ),
            user=f"Слово: {word}",
            max_tokens=100,
        )
