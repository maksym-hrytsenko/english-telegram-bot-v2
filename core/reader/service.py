"""A word sent from Lexi Reader (SPEC.md 5.4).

Duplicates follow the add-word mode (`_report_existing` in the vocab
handlers): a word the user already learns is not added again - only the
encounter in the book is recorded; a word from the shared dictionary is put
into the user's learning as it is; a new word is added with the sentence from
the book as its example and the book's translations (Ukrainian into
`words.translation`, other languages into `word_translations`). Fill-the-blank
sentences are not generated here: that mode generates them when the word
gets there.
"""

from dataclasses import dataclass

from core.common.i18n import DEFAULT_LANGUAGE, LANGUAGES
from core.reader.repository import ReaderRepository
from core.vocab.repository import VocabRepository

MAX_WORD = 80
MAX_TEXT = 1000

STATUS_ADDED = "added"
STATUS_EXISTS = "exists"


class InvalidWord(ValueError):
    pass


@dataclass
class ReaderWord:
    english: str
    translations: dict[str, str]
    sentence: str | None = None
    sentence_translations: dict[str, str] | None = None
    book: str | None = None
    level: str | None = None

    @classmethod
    def from_json(cls, data: dict) -> "ReaderWord":
        if not isinstance(data, dict):
            raise InvalidWord("body must be a JSON object")
        english = " ".join(str(data.get("english") or "").split())
        if not english or len(english) > MAX_WORD:
            raise InvalidWord("'english' must be 1-80 characters")
        translations = {k: " ".join(str(v).split()) for k, v in (data.get("translations") or {}).items()
                        if k in LANGUAGES and v}
        if not translations:
            raise InvalidWord("'translations' needs a Ukrainian or Russian translation")

        def text(key):
            value = data.get(key)
            return " ".join(str(value).split())[:MAX_TEXT] if value else None

        sentence_translations = {k: str(v)[:MAX_TEXT] for k, v in (data.get("sentence_translations") or {}).items()
                                 if k in LANGUAGES and v} or None
        return cls(english=english, translations=translations, sentence=text("sentence"),
                   sentence_translations=sentence_translations, book=text("book"), level=text("level"))


@dataclass
class ReaderResult:
    status: str
    english: str
    translation: str
    learned: bool

    def to_json(self) -> dict:
        return {"status": self.status, "english": self.english, "translation": self.translation, "learned": self.learned}


def add_from_reader(vocab: VocabRepository, reader: ReaderRepository, user_id: int, word: ReaderWord,
                    lang: str = DEFAULT_LANGUAGE) -> ReaderResult:
    sentence_translation = (word.sentence_translations or {}).get(lang) or next(iter((word.sentence_translations or {}).values()), None)
    existing = vocab.find_word(user_id, word.english)
    if existing is not None:
        if not existing.is_learned:
            vocab.mark_requested(user_id, existing.id)  # met again: wanted sooner
        reader.record_encounter(user_id, existing.id, word.book, word.sentence, sentence_translation)
        return ReaderResult(STATUS_EXISTS, existing.english, existing.translation, bool(existing.is_learned))

    known = vocab.find_in_dictionary(word.english, user_id)
    if known is not None:
        added = vocab.add_word(user_id, known.english, known.translation)
    else:
        ukrainian = word.translations.get(DEFAULT_LANGUAGE) or next(iter(word.translations.values()))
        added = vocab.add_word(user_id, word.english, ukrainian, word.sentence)
        for code, text in word.translations.items():
            if code != DEFAULT_LANGUAGE:
                vocab.set_word_translation(added.id, code, translation=text)
    reader.record_encounter(user_id, added.id, word.book, word.sentence, sentence_translation)
    shown = word.translations.get(lang) or added.translation
    return ReaderResult(STATUS_ADDED, added.english, shown, False)
