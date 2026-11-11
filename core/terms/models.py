from dataclasses import dataclass

STATUS_NEW = "new"
STATUS_LEARNED = "learned"


@dataclass
class ProfessionalTerm:
    id: int
    term_ru: str
    term_en: str
    context: str | None
    source: str
    status: str
    term_uk: str | None = None

    def native(self, lang: str = "uk") -> str:
        """The term in the user's language. The course was Russian, so
        `term_ru` is the original; Ukrainian falls back to it if missing."""
        if lang == "ru":
            return self.term_ru
        return self.term_uk or self.term_ru
