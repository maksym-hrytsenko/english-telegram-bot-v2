from core.common.storage.db import Database
from core.terms.models import STATUS_LEARNED, STATUS_NEW, ProfessionalTerm

_COLUMNS = "id, term_ru, term_uk, term_en, context, source, status"


class TermsRepository:
    def __init__(self, db: Database):
        self.db = db

    def upsert_terms(self, terms: list[dict]) -> None:
        """Add new terms and refresh edited ones; learning status is kept."""
        with self.db.connect() as conn:
            conn.executemany(
                """
                INSERT INTO professional_terms (term_ru, term_uk, term_en, context, source)
                VALUES (:term_ru, :term_uk, :term_en, :context, :source)
                ON CONFLICT(term_ru) DO UPDATE SET
                    term_uk = excluded.term_uk,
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
                f"SELECT {_COLUMNS} FROM professional_terms ORDER BY id"
            ).fetchall()
        return [ProfessionalTerm(**dict(row)) for row in rows]

    def get(self, term_id: int) -> ProfessionalTerm | None:
        with self.db.connect() as conn:
            row = conn.execute(f"SELECT {_COLUMNS} FROM professional_terms WHERE id = ?", (term_id,)).fetchone()
        return ProfessionalTerm(**dict(row)) if row else None

    def study_set(self, limit: int) -> list[ProfessionalTerm]:
        """Terms for one session: not-yet-learned ones in course order; once
        all are learned, a random selection for review."""
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM professional_terms WHERE status = ? ORDER BY id LIMIT ?", (STATUS_NEW, limit)
            ).fetchall()
            if not rows:
                rows = conn.execute(
                    f"SELECT {_COLUMNS} FROM professional_terms ORDER BY RANDOM() LIMIT ?", (limit,)
                ).fetchall()
        return [ProfessionalTerm(**dict(row)) for row in rows]

    def set_status(self, term_id: int, status: str) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE professional_terms SET status = ? WHERE id = ?", (status, term_id))
            conn.commit()

    def counts(self) -> tuple[int, int]:
        """(learned, total)."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT SUM(status = ?) AS learned, COUNT(*) AS total FROM professional_terms", (STATUS_LEARNED,)
            ).fetchone()
        return row["learned"] or 0, row["total"]
