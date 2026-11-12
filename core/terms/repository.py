from core.common.storage.scoped import UserScopedRepository
from core.terms.models import STATUS_LEARNED, STATUS_NEW, ProfessionalTerm

# Terms are shared; "✅ Знаю" is per user (user_terms, no row: new).
_SELECT = (
    "SELECT t.id, t.term_ru, t.term_uk, t.term_en, t.context, t.source, COALESCE(u.status, 'new') AS status "
    "FROM professional_terms t LEFT JOIN user_terms u ON u.term_id = t.id AND u.user_id = ? "
)


class TermsRepository(UserScopedRepository):
    """Progress belongs to `self.user_id` - the current user (SPEC.md 4.3)."""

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
            rows = conn.execute(f"{_SELECT} ORDER BY t.id", (self.user_id,)).fetchall()
        return [ProfessionalTerm(**dict(row)) for row in rows]

    def get(self, term_id: int) -> ProfessionalTerm | None:
        with self.db.connect() as conn:
            row = conn.execute(f"{_SELECT} WHERE t.id = ?", (self.user_id, term_id)).fetchone()
        return ProfessionalTerm(**dict(row)) if row else None

    def study_set(self, limit: int) -> list[ProfessionalTerm]:
        """Terms for one session: not-yet-learned ones in course order; once
        all are learned, a random selection for review."""
        with self.db.connect() as conn:
            rows = conn.execute(
                f"{_SELECT} WHERE COALESCE(u.status, 'new') = ? ORDER BY t.id LIMIT ?", (self.user_id, STATUS_NEW, limit)
            ).fetchall()
            if not rows:
                rows = conn.execute(f"{_SELECT} ORDER BY RANDOM() LIMIT ?", (self.user_id, limit)).fetchall()
        return [ProfessionalTerm(**dict(row)) for row in rows]

    def set_status(self, term_id: int, status: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO user_terms (user_id, term_id, status) VALUES (?, ?, ?) "
                "ON CONFLICT(user_id, term_id) DO UPDATE SET status = excluded.status",
                (self.user_id, term_id, status),
            )
            conn.commit()

    def counts(self) -> tuple[int, int]:
        """(learned, total)."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT SUM(COALESCE(u.status, 'new') = ?) AS learned, COUNT(*) AS total FROM professional_terms t "
                "LEFT JOIN user_terms u ON u.term_id = t.id AND u.user_id = ?",
                (STATUS_LEARNED, self.user_id),
            ).fetchone()
        return row["learned"] or 0, row["total"]
