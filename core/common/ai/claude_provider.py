import json
import logging
import sys

import anthropic

import config
from core.common.ai.provider import (
    WORD_OK,
    WORD_TYPO,
    WORD_UNKNOWN,
    AIGenerationError,
    Exercise,
    Feedback,
    FillBlankSentence,
    RuleExplanation,
    WordMaterial,
    WordCheck,
    WordSuggestion,
)

from core.common import usage_log
from core.common.i18n import DEFAULT_LANGUAGE, LANGUAGES, PROMPT_NAMES
from core.speech.models import SpeechReview, speech_review_from_dict
from core.writing.models import WritingReview, WritingTask, review_from_dict

logger = logging.getLogger(__name__)

# USD per 1M tokens (input, output), matched by model-name prefix. Source: Anthropic
# pricing, December 2026 (Haiku 5.5: prompts up to 100K tokens). Used only for the usage log.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}


def estimate_cost(model: str, usage) -> float:
    price = next((v for k, v in PRICES.items() if model.startswith(k)), None)
    if price is None or usage is None:
        return 0.0
    tokens_in = getattr(usage, "input_tokens", 0) or 0
    tokens_out = getattr(usage, "output_tokens", 0) or 0
    return tokens_in * price[0] / 1e6 + tokens_out * price[1] / 1e6


def _calling_feature() -> str:
    """Name of the public method that asked for the completion (e.g. "check_sentence")."""
    frame = sys._getframe(2)
    while frame is not None and frame.f_code.co_name in ("_complete", "_complete_json"):
        frame = frame.f_back
    return frame.f_code.co_name if frame is not None else "unknown"

# Languages besides Ukrainian the bot teaches from (SPEC.md 5.1). Content the
# AI creates (sentence translations, word translations, practice tasks) comes
# back in all of them at once, so switching the language never leaves holes.
_OTHER_LANGUAGES = [code for code in LANGUAGES if code != DEFAULT_LANGUAGE]
_OTHER_EXAMPLE = ", ".join(f'"{code}": "..."' for code in _OTHER_LANGUAGES)


def _also_in_other_languages(what: str) -> str:
    names = ", ".join(f"{code} — {PROMPT_NAMES[code]}" for code in _OTHER_LANGUAGES)
    return (
        f' Додай поле "translations" — {what} іншими мовами ({names}): об\'єкт {{{_OTHER_EXAMPLE}}}. '
        "Перекладай природно, як сказав би носій мови, а не дослівно з української."
    )


def _translations(raw) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    return {code: str(raw[code]).strip() for code in _OTHER_LANGUAGES if str(raw.get(code) or "").strip()}


def _answer_language(lang: str) -> str:
    """Prompts are written in Ukrainian; for another language the texts meant
    for the learner must come back in it."""
    if lang not in LANGUAGES or lang == DEFAULT_LANGUAGE:
        return ""
    return (
        f"\n\nВАЖЛИВО: учень вивчає англійську з {PROMPT_NAMES[lang].replace('ою', 'ої')} мови. Усі тексти для "
        f"учня (пояснення, коментарі, підсумок, фідбек) пиши {PROMPT_NAMES[lang]}, а не українською."
    )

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


# One line per practice type (core/practice/modes.py): what makes a good task.
# The exact field format comes from the prepared examples sent with it.
_PRACTICE_INSTRUCTIONS = {
    "build": (
        "«Збери речення». uk — природне українське речення; en — його точний англійський переклад, "
        "6-11 слів, з цікавою граматикою (часи, модальні, умовні, пасив, порядок слів у питаннях, "
        "прислівники частоти). Перше слово en не власна назва, без цифр. extra — 1-3 слова-пастки, "
        "яких немає в реченні, що перевіряють типову помилку (since/for, did/was, a/the, make/do). "
        "alternatives — інші правильні порядки тих самих слів, лише якщо вони справді можливі."
    ),
    "dictation": (
        "«Диктант»: речення буде озвучене, учень пише його. en — природне речення 6-14 слів "
        "зі словами, що звучать схоже або часто пишуться з помилками (their/there, weather, "
        "although, quite/quiet, скорочення), без цифр і власних назв з незвичним написанням; "
        "uk — переклад."
    ),
    "find_error": (
        "«Знайди помилку»: sentence — речення 6-12 слів з РІВНО однією типовою для українців помилкою, "
        "яку можна виправити заміною або видаленням одного слова (часи, he/she + -s, прийменники, артиклі, "
        "much/many, say/tell, герундій/інфінітив, порівняння). error — це слово точно як у реченні "
        "(трапляється в реченні один раз), answer — правильна заміна, options — 3 варіанти заміни "
        "з answer, два інших теж неправильні; варіант \"—\" означає «слово зайве, прибрати». explanation — коротке пояснення правила українською, "
        "uk — переклад виправленого речення."
    ),
    "definition": (
        "«Слово за визначенням»: definition — просте англійське визначення в стилі словника для "
        "учнів (не містить саме слово), answer — слово рівня B1-B2, options — 4 слова тієї ж "
        "частини мови з близьких тем, але лише answer підходить. uk — переклад answer, example — "
        "коротке речення з цим словом."
    ),
    "collocation": (
        "«Колокації»: sentence — природне речення з одним ___ на місці слова стійкого "
        "словосполучення (make/do/take/have/get/pay/catch, прийменники після прикметників, "
        "дієслово + іменник, прикметник + іменник); answer — слово у формі, що стоїть у пропуску; "
        "options — 4 варіанти в тій самій формі, три з них — типові кальки з української; phrase — "
        "словосполучення в базовій формі, uk — його переклад."
    ),
    "dialogue": (
        "«Заверши діалог»: situation — ситуація українською (кафе, робота, подорож, лікар, "
        "магазин, дзвінок, small talk), lines — 2-4 репліки \"Ім'я: текст\", остання — "
        "\"You: ___\". options — 3 репліки англійською, граматично правильні, але лише answer "
        "доречна за змістом, ввічливістю й регістром; explanation — українською, чому саме вона."
    ),
    "blitz": (
        "«Бліц»: дуже короткі питання на 2-3 секунди — q до 60 символів, options — 4 короткі "
        "варіанти. Мікс: переклад слова (\"🇺🇦 впевнений\" → confident), прийменники "
        "(\"interested ___ art\"), неправильні дієслова (\"bring → past\"), антоніми/синоніми, "
        "форми слів, артиклі."
    ),
}


class ClaudeProvider:
    def __init__(self, api_key: str | None = None, model: str | None = None):
        self._client = anthropic.Anthropic(api_key=api_key or config.ANTHROPIC_API_KEY)
        self._model = model or config.LLM_MODEL

    def _complete(self, system: str, user: str, max_tokens: int = 1024, temperature: float | None = None) -> str:
        extra = {} if temperature is None else {"temperature": temperature}
        try:
            response = self._client.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                **extra,
            )
        except Exception:
            logger.exception("Claude API call failed")
            raise AIGenerationError("AI request failed")
        usage = getattr(response, "usage", None)
        usage_log.record(_calling_feature(), model=self._model, usage=usage,
                         cost_usd=estimate_cost(self._model, usage))

        text = "".join(
            block.text for block in response.content if getattr(block, "type", None) == "text"
        ).strip()
        if not text:
            logger.error("Claude API returned an empty response")
            raise AIGenerationError("AI returned an empty response")
        return text

    def _complete_json(self, system: str, user: str, max_tokens: int = 1024, temperature: float | None = None) -> dict:
        text = self._complete(
            system + "\n\nВідповідай ЛИШЕ JSON-об'єктом, без markdown-огорожі, без пояснень навколо.",
            user,
            max_tokens=max_tokens,
            temperature=temperature,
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

    def check_sentence(self, sentence: str, target_words: list[str], lang: str = DEFAULT_LANGUAGE) -> Feedback:
        word_list = ", ".join(target_words)
        data = self._complete_json(
            system=(
                "Ти — вчитель англійської. Перевіряєш речення учня: чи воно "
                "граматично коректне і чи доречно використовує задані слова (форми "
                "слів можуть відрізнятись від початкових — це нормально). Якщо задане "
                "слово вжито неправильно, не пропонуй замість нього інше слово: поясни, "
                "як правильно вживати саме це слово (конструкція, прийменник, сполучуваність), "
                'і покажи виправлене речення з ним. Відповідай '
                'JSON: {"correct": true|false, "message": "короткий фідбек '
                'українською по суті, 1-3 речення"}' + _answer_language(lang)
            ),
            user=f"Слова, які мають бути використані: {word_list}\nРечення учня: {sentence}",
            max_tokens=400,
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

    def translate_all(self, word: str) -> dict[str, str]:
        """The word in every supported language in one request."""
        names = ", ".join(f'"{code}" — {PROMPT_NAMES[code]}' for code in LANGUAGES)
        data = self._complete_json(
            system=(
                "Ти — перекладач. Дай короткий переклад англійського слова чи фрази кожною з мов: "
                f"{names}. Якщо є кілька важливих значень — до 2-3 через кому, без пояснень. "
                "Відповідай JSON: {" + ", ".join(f'"{c}": "..."' for c in LANGUAGES) + "}"
            ),
            user=word,
            max_tokens=150,
        )
        result = {code: str(data.get(code) or "").strip() for code in LANGUAGES} if isinstance(data, dict) else {}
        if not result.get(DEFAULT_LANGUAGE):
            raise AIGenerationError("AI returned no translation")
        return {k: v for k, v in result.items() if v}

    def check_word(self, text: str) -> WordCheck:
        data = self._complete_json(
            system=(
                "Ти — асистент для вивчення англійської. Користувач хоче додати у свій "
                "словник англійське слово або сталий вираз (phrasal verb, ідіому). "
                "Визнач, що він написав:\n"
                '- "ok": існуюче англійське слово чи вираз, написане правильно (регістр і '
                'зайві пробіли не важливі). "word" — правильне написання (малими літерами, '
                'крім власних назв і абревіатур), "translation" — короткий український '
                "переклад, 1-3 основних значення через кому.\n"
                '- "typo": англійське слово з помилкою, яке можна впізнати. "suggestions" — '
                "1-4 найімовірніші правильні слова, від найімовірнішого.\n"
                '- "unknown": беззмістовний набір символів або не англійське слово.\n'
                'Відповідай JSON: {"status": "ok"|"typo"|"unknown", "word": "...", '
                '"translation": "...", "translations": {' + _OTHER_EXAMPLE + '}, "suggestions": [{"word": "...", "translation": '
                '"короткий переклад", "translations": {' + _OTHER_EXAMPLE + '}}]}. Для "ok" suggestions — [], для "typo" і "unknown" '
                'word і translation — "". "translations" — той самий короткий переклад іншими мовами '
                "(природно, не дослівно з української)."
            ),
            user=text,
            max_tokens=300,
        )
        status = data.get("status")
        if status == WORD_OK:
            word, translation = str(data.get("word") or "").strip(), str(data.get("translation") or "").strip()
            if word and translation:
                return WordCheck(
                    status=WORD_OK, word=word, translation=translation,
                    translations=_translations(data.get("translations")),
                )
        elif status == WORD_TYPO:
            suggestions = [
                WordSuggestion(
                    word=str(s["word"]).strip(),
                    translation=str(s.get("translation") or "").strip(),
                    translations=_translations(s.get("translations")),
                )
                for s in data.get("suggestions") or []
                if isinstance(s, dict) and str(s.get("word") or "").strip()
            ]
            return WordCheck(status=WORD_TYPO, suggestions=suggestions[:4]) if suggestions else WordCheck(status=WORD_UNKNOWN)
        elif status == WORD_UNKNOWN:
            return WordCheck(status=WORD_UNKNOWN)
        logger.error("Claude API returned an unusable word check: %r", data)
        raise AIGenerationError("AI returned an unusable word check")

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

    # --- речення з пропуском (слова на день) -------------------------

    def generate_fill_blank_sentence(
        self, word: str, translation: str, avoid: list[str] | None = None
    ) -> FillBlankSentence:
        """`avoid` - the word's sentences that already exist: the new one must
        be clearly different from them (user feedback: AI sentences used to
        repeat an existing one with a single word changed)."""
        existing = "\n".join(f"- {a}" for a in (avoid or []))
        user = f"Слово: {word} ({translation})"
        if existing:
            user += (
                "\n\nУже є такі речення з цим словом — НЕ повторюй їх і не перефразовуй, "
                f"придумай зовсім іншу ситуацію:\n{existing}"
            )
        data = self._complete_json(
            system=(
                "Створюєш одне коротке природне речення англійською (рівень A2-B1) "
                "для вправи 'встав слово'. Речення має використовувати задане слово "
                "в заданому значенні (форму можна змінювати), але замість самого "
                'слова постав рівно один пропуск "___". Покажи одне з популярних, '
                "живих уживань слова: типову колокацію, фразу чи ситуацію з реального "
                "мовлення. Якщо вже є речення з цим словом, нове має відрізнятися від "
                "усіх: інша тема й ситуація, інша колокація, по можливості інша "
                "граматична форма слова (час, число, частина мови) і інша будова "
                "речення — а не заміна одного-двох слів. Відповідай JSON: "
                '{"sentence": "речення з ___", "answer": "слово саме в тій формі, '
                'що стоїть у пропуску", "translation": "переклад повного речення '
                'українською", "translations": {' + _OTHER_EXAMPLE + '}}.'
                + _also_in_other_languages("переклад повного речення")
            ),
            user=user,
            max_tokens=200,
            temperature=1.0,
        )
        result = _parse_fill_blank(data)
        if result is None:
            raise AIGenerationError("AI returned an unusable sentence")
        return result

    def generate_fill_blank_sentences(self, word: str, translation: str, count: int) -> list[FillBlankSentence]:
        return self.generate_word_material(word, translation, count).sentences

    def generate_word_material(self, word: str, translation: str, count: int) -> WordMaterial:
        """`count` sentences in one request (cheaper than `count` separate
        calls), plus a usage note when the word is easy to confuse with
        another (say/tell, borrow/lend...). Unusable sentences are dropped;
        fails only if none is usable."""
        data = self._complete_json(
            system=(
                f"Створюєш {count} різні короткі природні речення англійською (рівень A2-B1) "
                "для вправи 'встав слово'. Кожне речення використовує задане слово в "
                "заданому значенні (форму можна змінювати; речення мають відрізнятись "
                "контекстом і, де можливо, формою слова), але замість самого слова стоїть "
                'рівно один пропуск "___". '
                "Крім того, вирішіть, чи українськомовний учень легко сплутає це слово з іншим "
                "англійським словом з тим самим чи схожим перекладом (наприклад say/tell, "
                "borrow/lend, rob/steal, actual/current). Лише якщо так — usage_note: 2-3 короткі "
                "речення українською, коли вживати саме це слово й чим воно відрізняється від "
                "схожого, з міні-прикладом англійською. Якщо плутанини немає — usage_note: \"\". "
                'Відповідай JSON: {"sentences": [{"sentence": '
                '"речення з ___", "answer": "слово саме в тій формі, що стоїть у пропуску", '
                '"translation": "переклад повного речення українською", "translations": {' + _OTHER_EXAMPLE + '}}], '
                '"usage_note": "", "usage_note_translations": {' + _OTHER_EXAMPLE + '}}. '
                "translations кожного речення — його переклад іншими мовами; usage_note_translations — "
                "та сама примітка іншими мовами (порожні, якщо usage_note порожня). Перекладай природно, не дослівно."
            ),
            user=f"Слово: {word} ({translation})",
            max_tokens=250 + 150 * count,
        )
        items = data.get("sentences") if isinstance(data, dict) else None
        result = [s for s in map(_parse_fill_blank, items or []) if s is not None][:count]
        if not result:
            raise AIGenerationError("AI returned no usable sentences")
        note = str(data.get("usage_note") or "").strip() if isinstance(data, dict) else ""
        note_translations = _translations(data.get("usage_note_translations")) if note else {}
        return WordMaterial(sentences=result, usage_note=note or None, usage_note_translations=note_translations)


    # --- тренування ------------------------------------------------------

    def generate_practice_tasks(self, mode: str, examples: list[dict], avoid: list[str], count: int) -> list[dict]:
        """`count` new tasks of one practice type in one request. Returns the
        raw items; core/practice/content.py validates them and drops bad ones."""
        rules = _PRACTICE_INSTRUCTIONS[mode]
        sample = "\n".join(json.dumps(e, ensure_ascii=False) for e in examples)
        taken = "\n".join(f"- {a}" for a in avoid)
        data = self._complete_json(
            system=(
                "Ти — досвідчений автор навчальних матеріалів з англійської для українськомовного "
                "учня рівня B1-B2. Створюєш завдання для тренування в Telegram-боті. Завдання мають "
                "бути змістовними, природними (живе сучасне англійське мовлення, без штучних речень) "
                "і не надто простими, але однозначними: рівно одна правильна відповідь.\n\n"
                f"Тип завдання: {rules}\n\n"
                "Зразки (точно той самий формат полів і та сама якість — поле \"id\" не потрібне):\n"
                f"{sample}\n\n"
                f'Відповідай JSON: {{"tasks": [ ... ]}} — рівно {count} нових різних завдань, різноманітних '
                "за темами й граматикою.\n\n"
                "Поля завдання українською (uk, explanation, situation, а q — якщо воно українською) потрібні "
                "й іншими мовами: додай у кожне завдання \"translations\": {"
                + ", ".join(f'"{code}": {{ті самі поля {PROMPT_NAMES[code]}}}' for code in _OTHER_LANGUAGES)
                + "}. Перекладай природно, не дослівно; у q зберігай прапорець-позначку на початку (для "
                "не української мови заміни 🇺🇦 на 🌐)."
            ),
            user=f"Ці завдання вже є, не повторюй їх і не роби надто схожих:\n{taken or '(поки немає)'}",
            max_tokens=400 + (120 if mode == "blitz" else 320) * count,
        )
        items = data.get("tasks") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            raise AIGenerationError("AI returned no practice tasks")
        return items

    # --- письмо ----------------------------------------------------------

    def review_writing(self, text: str, task: WritingTask, lang: str = DEFAULT_LANGUAGE) -> WritingReview:
        """One request: scores, CEFR level, every error with a fix and a
        Ukrainian explanation, per-word usage, the corrected text. ~1.5k
        input + ~1-1.5k output tokens with Haiku 4.5 = about $0.005-0.008."""
        limits = f"{task.min_words}-{task.max_words}" if task.max_words else f"від {task.min_words}"
        user = (
            f"Завдання: {task.topic_en}\n"
            f"Обсяг: {limits} слів.\n"
            f"Обов'язкові слова: {', '.join(task.target_words)}\n\n"
            f"Текст учня:\n{text}"
        )
        data = self._complete_json(system=_WRITING_SYSTEM + _answer_language(lang), user=user, max_tokens=2500)
        review = review_from_dict(data, task.target_words)
        if review is None:
            raise AIGenerationError("AI returned an unusable writing review")
        return review

    # --- говоріння -------------------------------------------------------

    def review_speech(self, text: str, spoken: bool, lang: str = DEFAULT_LANGUAGE) -> SpeechReview:
        """One request: every mistake in what the learner said, how to use the
        misused words, and the same thing said naturally. ~700 input + ~400
        output tokens."""
        source = (
            "Це автоматичне розпізнавання голосу учня: розділові знаки й великі літери не оцінюй; "
            "слово, яке явно розпізнано хибно (звучить схоже, але безглузде в реченні), не вважай помилкою учня."
            if spoken else "Учень набрав це текстом у режимі розмовної практики."
        )
        data = self._complete_json(system=_SPEECH_SYSTEM + _answer_language(lang), user=f"{source}\n\nСказане:\n{text}",
                                   max_tokens=1500)
        review = speech_review_from_dict(data)
        if review is None:
            raise AIGenerationError("AI returned an unusable speech review")
        return review


_SPEECH_SYSTEM = (
    "Ти — уважний і доброзичливий викладач англійської для українськомовного учня рівня B1. "
    "Учень говорить англійською в розмовній практиці; розбери сказане. "
    "Випиши помилки: граматика, неправильно вжиті слова, неприродні вирази, калька з української. "
    "fragment — точний фрагмент сказаного, correction — як правильно, explanation — коротко українською, чому. "
    "Якщо слово доречне за змістом, але вжите неправильно (форма, конструкція, прийменник, сполучуваність), "
    "не заміняй його іншим словом: виправ конструкцію з тим самим словом і поясни, як правильно вживати саме "
    "це слово. Інше слово пропонуй лише тоді, коли вжите зовсім не підходить за змістом, і тоді поясни, що "
    "воно означає. Дрібниці розмовного мовлення (um, well, повтори) помилками не вважай. "
    "natural — те саме, сказане правильно й природно, як сказав би носій, зберігаючи зміст учня. "
    "summary — 1-2 речення українською: що вийшло добре і головна порада. "
    'Відповідай JSON: {"summary": "...", "errors": [{"fragment": "...", "correction": "...", '
    '"explanation": "..."}], "natural": "..."}'
)


_WRITING_SYSTEM = (
    "Ти — уважний і доброзичливий викладач англійської для українськомовного учня рівня B1. "
    "Перевіряєш його письмовий текст. Оціни за 4 критеріями цілими балами 0-5: "
    "task (наскільки розкрито тему/завдання й дотримано обсягу), grammar (граматика), "
    "vocabulary (лексика: різноманітність і доречність), coherence (зв'язність і логіка). "
    "Визнач орієнтовний рівень CEFR тексту (A1-C2). "
    "Випиши ВСІ помилки (граматика, лексика, правопис, артиклі, прийменники, неприродні вирази): "
    "fragment — точний фрагмент з тексту учня, correction — як правильно, explanation — коротке "
    "пояснення українською, чому так. "
    "Якщо учень вжив слово, доречне за змістом, але неправильно (форма, конструкція, прийменник, "
    "сполучуваність, порядок слів), НЕ заміняй його іншим словом: correction лишає те саме слово "
    "в правильній конструкції, а explanation пояснює, як правильно вживати саме це слово "
    "(з чим воно сполучається, яка конструкція після нього) і чим помилка відрізняється від правильного "
    "варіанта. Інше слово пропонуй лише тоді, коли вжите зовсім не підходить за змістом, — і тоді теж поясни, "
    "що означає вжите слово і де воно доречне. "
    "Для кожного обов'язкового слова: used — чи вжите воно в тексті (у будь-якій формі), "
    "correct — чи вжите правильно за змістом і граматикою, comment — якщо вжито неточно, коротко "
    "українською поясни, як правильно вживати саме це слово, і дай правильне речення з ним "
    "(не відповідь «тут краще інше слово»); якщо не вжито — коротко, як його можна було вжити. "
    "summary — 1-2 речення українською: загальне враження й головна порада. "
    "corrected_text — увесь текст учня з виправленими помилками, зберігаючи його стиль і зміст. "
    'Відповідай JSON: {"scores": {"task": 0, "grammar": 0, "vocabulary": 0, "coherence": 0}, '
    '"level": "B1", "summary": "...", "errors": [{"fragment": "...", "correction": "...", '
    '"explanation": "..."}], "word_usage": [{"word": "...", "used": true, "correct": true, '
    '"comment": ""}], "corrected_text": "..."}'
)


def _parse_fill_blank(data) -> FillBlankSentence | None:
    try:
        result = FillBlankSentence(
            sentence=str(data["sentence"]).strip(),
            answer=str(data["answer"]).strip(),
            translation=str(data["translation"]).strip(),
            translations=_translations(data.get("translations")),
        )
    except (KeyError, TypeError):
        logger.error("Claude API returned an incomplete fill-blank sentence: %r", data)
        return None
    if result.sentence.count("___") != 1 or not result.answer or not result.translation:
        logger.error("Claude API returned an unusable fill-blank sentence: %r", data)
        return None
    return result
