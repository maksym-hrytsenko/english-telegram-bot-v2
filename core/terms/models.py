from dataclasses import dataclass

STATUS_NEW = "new"


@dataclass
class ProfessionalTerm:
    id: int
    term_ru: str
    term_en: str
    context: str | None
    source: str
    status: str
