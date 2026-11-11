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

    @property
    def native(self) -> str:
        """What the user sees as the translation: Ukrainian (Russian only
        for a term that has no Ukrainian yet)."""
        return self.term_uk or self.term_ru
