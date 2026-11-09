from core.common.storage.db import Database
from core.terms.models import ProfessionalTerm


class TermsRepository:
    def __init__(self, db: Database):
        self.db = db

    def upsert_terms(self, terms: list[dict]) -> None:
        """Add new terms and refresh edited ones; learning status is kept."""
        with self.db.connect() as conn:
            conn.executemany(
                """
                INSERT INTO professional_terms (term_ru, term_en, context, source)
                VALUES (:term_ru, :term_en, :context, :source)
                ON CONFLICT(term_ru) DO UPDATE SET
                    term_en = excluded.term_en,
                    context = excluded.context,
                    source = excluded.source
                """,
                terms,
            )
            conn.commit()

    def get_all(self) -> list[ProfessionalTerm]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, term_ru, term_en, context, source, status FROM professional_terms ORDER BY id"
            ).fetchall()
        return [ProfessionalTerm(**dict(row)) for row in rows]
