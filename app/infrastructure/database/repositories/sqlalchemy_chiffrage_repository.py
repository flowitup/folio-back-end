"""SQLAlchemy adapter implementing ChiffrageRepositoryPort."""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.application.chiffrage.exceptions import (
    RoomAlreadyExistsError,
    PhaseAlreadyExistsError,
    StoreAlreadyExistsError,
    UnitAlreadyExistsError,
)
from app.domain.entities.chiffrage_article import ChiffrageArticle
from app.domain.entities.chiffrage_poste import ChiffragePoste
from app.domain.entities.chiffrage_quote import ChiffrageQuote
from app.domain.entities.chiffrage_room import ChiffrageRoom
from app.domain.entities.chiffrage_phase import ChiffragePhase
from app.domain.entities.chiffrage_store import ChiffrageStore
from app.domain.entities.chiffrage_unit import ChiffrageUnit
from app.infrastructure.database.models.chiffrage_article import ChiffrageArticleModel
from app.infrastructure.database.models.chiffrage_poste import ChiffragePosteModel
from app.infrastructure.database.models.chiffrage_quote import ChiffrageQuoteModel
from app.infrastructure.database.models.chiffrage_store import ChiffrageStoreModel
from app.infrastructure.database.models.chiffrage_room import ChiffrageRoomModel
from app.infrastructure.database.models.chiffrage_phase import ChiffragePhaseModel
from app.infrastructure.database.models.bibliotheque_product import BibliothequeProductModel
from app.infrastructure.database.models.bibliotheque_supplier import BibliothequeSupplierModel
from app.infrastructure.database.models.project import ProjectModel
from app.infrastructure.database.models.chiffrage_unit import ChiffrageUnitModel


class SqlAlchemyChiffrageRepository:
    """CRUD + tree read for the chiffrage aggregate.

    SQLAlchemy 2.0 style throughout (select(), no legacy Query API).
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def _flush_unique(self, orm, constraint: tuple[str, ...], error: Exception) -> None:
        """Write ``orm`` in a savepoint; a clash on ``constraint`` raises ``error`` (a 409).

        The use cases check that a name is free first, but two concurrent requests
        both pass that check and the unique index refuses the second write, which
        surfaced as a 500. The savepoint keeps the session usable after it.
        ``constraint`` holds what identifies the clash in the driver's message:
        Postgres names the constraint, SQLite (tests) lists its columns.
        """
        try:
            with self._session.begin_nested():
                self._session.add(orm)
        except IntegrityError as exc:
            if any(marker in str(exc.orig) for marker in constraint):
                raise error from exc
            raise

    # ------------------------------------------------------------------
    # Tree read
    # ------------------------------------------------------------------

    def get_tree(
        self, project_id: UUID
    ) -> tuple[list[ChiffragePoste], dict[UUID, list[ChiffrageArticle]], dict[UUID, list[ChiffrageQuote]]]:
        """Return the project's whole chiffrage in exactly three queries.

        One query per level, keyed in Python — never one query per article.
        """
        poste_rows = (
            self._session.execute(
                select(ChiffragePosteModel)
                .where(ChiffragePosteModel.project_id == project_id)
                .order_by(ChiffragePosteModel.position, ChiffragePosteModel.created_at)
            )
            .scalars()
            .all()
        )
        postes = [r.to_entity() for r in poste_rows]
        poste_ids = [p.id for p in postes]

        articles_by_poste: dict[UUID, list[ChiffrageArticle]] = {pid: [] for pid in poste_ids}
        quotes_by_article: dict[UUID, list[ChiffrageQuote]] = {}
        if not poste_ids:
            return postes, articles_by_poste, quotes_by_article

        article_rows = (
            self._session.execute(
                select(ChiffrageArticleModel)
                .where(ChiffrageArticleModel.poste_id.in_(poste_ids))
                .order_by(ChiffrageArticleModel.position, ChiffrageArticleModel.created_at)
            )
            .scalars()
            .all()
        )
        article_ids = []
        for row in article_rows:
            entity = row.to_entity()
            articles_by_poste.setdefault(entity.poste_id, []).append(entity)
            article_ids.append(entity.id)
            quotes_by_article[entity.id] = []

        if not article_ids:
            return postes, articles_by_poste, quotes_by_article

        quote_rows = (
            self._session.execute(
                select(ChiffrageQuoteModel)
                .where(ChiffrageQuoteModel.article_id.in_(article_ids))
                .order_by(ChiffrageQuoteModel.unit_price_ht, ChiffrageQuoteModel.created_at)
            )
            .scalars()
            .all()
        )
        for row in quote_rows:
            entity = row.to_entity()
            quotes_by_article.setdefault(entity.article_id, []).append(entity)

        return postes, articles_by_poste, quotes_by_article

    # ------------------------------------------------------------------
    # Poste
    # ------------------------------------------------------------------

    def find_poste(self, poste_id: UUID) -> Optional[ChiffragePoste]:
        orm = self._session.get(ChiffragePosteModel, poste_id)
        return orm.to_entity() if orm is not None else None

    def add_poste(self, poste: ChiffragePoste) -> None:
        self._session.add(ChiffragePosteModel.from_entity(poste))
        self._session.flush()

    def save_poste(self, poste: ChiffragePoste) -> None:
        orm = self._session.get(ChiffragePosteModel, poste.id)
        if orm is None:
            return
        orm.name = poste.name
        orm.note = poste.note
        orm.position = poste.position
        orm.status = poste.status
        orm.progress_note = poste.progress_note
        orm.progress_at = poste.progress_at
        orm.updated_at = poste.updated_at
        self._session.flush()

    def delete_poste(self, poste_id: UUID) -> None:
        orm = self._session.get(ChiffragePosteModel, poste_id)
        if orm is not None:
            # The poste's stages go with it. Explicit for the same reason as
            # delete_room: SQLite in the test suite does not enforce the FK cascade.
            self._session.execute(
                delete(ChiffragePhaseModel).where(ChiffragePhaseModel.poste_id == poste_id),
                execution_options={"synchronize_session": False},
            )
            self._session.delete(orm)
            self._session.flush()

    def max_poste_position(self, project_id: UUID) -> int:
        value = self._session.execute(
            select(func.max(ChiffragePosteModel.position)).where(ChiffragePosteModel.project_id == project_id)
        ).scalar()
        return int(value) if value is not None else 0

    def postes_for_project(self, project_id: UUID) -> list[ChiffragePoste]:
        rows = (
            self._session.execute(
                select(ChiffragePosteModel)
                .where(ChiffragePosteModel.project_id == project_id)
                .order_by(ChiffragePosteModel.position, ChiffragePosteModel.created_at)
            )
            .scalars()
            .all()
        )
        return [r.to_entity() for r in rows]

    # ------------------------------------------------------------------
    # Article
    # ------------------------------------------------------------------

    def find_article(self, article_id: UUID) -> Optional[ChiffrageArticle]:
        orm = self._session.get(ChiffrageArticleModel, article_id)
        return orm.to_entity() if orm is not None else None

    def find_article_for_update(self, article_id: UUID) -> Optional[ChiffrageArticle]:
        """Row-locked read; degrades to a plain SELECT on SQLite (tests)."""
        stmt = select(ChiffrageArticleModel).where(ChiffrageArticleModel.id == article_id).with_for_update()
        orm = self._session.execute(stmt).scalar_one_or_none()
        return orm.to_entity() if orm is not None else None

    def add_article(self, article: ChiffrageArticle) -> None:
        self._session.add(ChiffrageArticleModel.from_entity(article))
        self._session.flush()

    def save_article(self, article: ChiffrageArticle) -> None:
        orm = self._session.get(ChiffrageArticleModel, article.id)
        if orm is None:
            return
        orm.name = article.name
        orm.quantity = article.quantity
        orm.unit = article.unit
        orm.note = article.note
        orm.room_id = article.room_id
        orm.phase_id = article.phase_id
        orm.image_storage_key = article.image_storage_key
        orm.purchased_at = article.purchased_at
        orm.purchased_quantity = article.purchased_quantity
        orm.returned_quantity = article.returned_quantity
        orm.position = article.position
        orm.updated_at = article.updated_at
        self._session.flush()

    def delete_article(self, article_id: UUID) -> None:
        orm = self._session.get(ChiffrageArticleModel, article_id)
        if orm is not None:
            self._session.delete(orm)
            self._session.flush()

    def max_article_position(self, poste_id: UUID) -> int:
        value = self._session.execute(
            select(func.max(ChiffrageArticleModel.position)).where(ChiffrageArticleModel.poste_id == poste_id)
        ).scalar()
        return int(value) if value is not None else 0

    def articles_in_poste(self, poste_id: UUID) -> list[ChiffrageArticle]:
        rows = (
            self._session.execute(
                select(ChiffrageArticleModel)
                .where(ChiffrageArticleModel.poste_id == poste_id)
                .order_by(ChiffrageArticleModel.position, ChiffrageArticleModel.created_at)
            )
            .scalars()
            .all()
        )
        return [r.to_entity() for r in rows]

    # ------------------------------------------------------------------
    # Quote
    # ------------------------------------------------------------------

    def find_quote(self, quote_id: UUID) -> Optional[ChiffrageQuote]:
        orm = self._session.get(ChiffrageQuoteModel, quote_id)
        return orm.to_entity() if orm is not None else None

    def add_quote(self, quote: ChiffrageQuote) -> None:
        self._session.add(ChiffrageQuoteModel.from_entity(quote))
        self._session.flush()

    def save_quote(self, quote: ChiffrageQuote) -> None:
        orm = self._session.get(ChiffrageQuoteModel, quote.id)
        if orm is None:
            return
        orm.store_id = quote.store_id
        orm.supplier_id = quote.supplier_id
        orm.supplier_name = quote.supplier_name
        orm.library_product_id = quote.library_product_id
        orm.unit_price_ht = quote.unit_price_ht
        orm.tva_rate = quote.tva_rate
        orm.product_url = quote.product_url
        orm.note = quote.note
        orm.is_selected = quote.is_selected
        orm.updated_at = quote.updated_at
        self._session.flush()

    def delete_quote(self, quote_id: UUID) -> None:
        orm = self._session.get(ChiffrageQuoteModel, quote_id)
        if orm is not None:
            self._session.delete(orm)
            self._session.flush()

    def clear_selection(self, article_id: UUID) -> None:
        """Unselect every quote of the article in one statement.

        synchronize_session=False because the caller re-reads the affected rows
        through the repository rather than relying on identity-map state.
        """
        self._session.execute(
            update(ChiffrageQuoteModel)
            .where(ChiffrageQuoteModel.article_id == article_id, ChiffrageQuoteModel.is_selected.is_(True))
            .values(is_selected=False),
            execution_options={"synchronize_session": False},
        )
        self._session.flush()

    # ------------------------------------------------------------------
    # Rooms
    # ------------------------------------------------------------------

    def list_rooms(self, project_id: UUID) -> list[ChiffrageRoom]:
        rows = (
            self._session.execute(
                select(ChiffrageRoomModel)
                .where(ChiffrageRoomModel.project_id == project_id)
                .order_by(ChiffrageRoomModel.position, ChiffrageRoomModel.created_at)
            )
            .scalars()
            .all()
        )
        return [r.to_entity() for r in rows]

    def find_room(self, room_id: UUID) -> Optional[ChiffrageRoom]:
        orm = self._session.get(ChiffrageRoomModel, room_id)
        return orm.to_entity() if orm is not None else None

    def room_name_exists(self, project_id: UUID, name: str, exclude_id: Optional[UUID] = None) -> bool:
        """Whether the project already has a room under this name, case-insensitively (same rule as shops)."""
        stmt = select(ChiffrageRoomModel.id).where(
            ChiffrageRoomModel.project_id == project_id,
            func.lower(ChiffrageRoomModel.name) == name.strip().lower(),
        )
        if exclude_id is not None:
            stmt = stmt.where(ChiffrageRoomModel.id != exclude_id)
        return self._session.execute(stmt).first() is not None

    def add_room(self, room: ChiffrageRoom) -> None:
        self._flush_unique(
            ChiffrageRoomModel.from_entity(room),
            ("uq_chiffrage_rooms_project_name", "chiffrage_rooms.project_id, chiffrage_rooms.name"),
            RoomAlreadyExistsError(f"Room '{room.name}' already exists in this project."),
        )

    def save_room(self, room: ChiffrageRoom) -> None:
        orm = self._session.get(ChiffrageRoomModel, room.id)
        if orm is None:
            return
        orm.name = room.name
        orm.position = room.position
        orm.updated_at = room.updated_at
        self._session.flush()

    def delete_room(self, room_id: UUID) -> None:
        orm = self._session.get(ChiffrageRoomModel, room_id)
        if orm is None:
            return
        # Detach the articles here rather than leaning on ON DELETE SET NULL:
        # SQLite does not enforce foreign keys by default, so the cascade would
        # fire on Postgres and silently not in the test suite. The FK stays as a
        # backstop for rows written outside this path.
        self._session.execute(
            update(ChiffrageArticleModel).where(ChiffrageArticleModel.room_id == room_id).values(room_id=None),
            execution_options={"synchronize_session": False},
        )
        self._session.delete(orm)
        self._session.flush()

    def max_room_position(self, project_id: UUID) -> int:
        value = self._session.execute(
            select(func.max(ChiffrageRoomModel.position)).where(ChiffrageRoomModel.project_id == project_id)
        ).scalar()
        return int(value) if value is not None else 0

    # ------------------------------------------------------------------
    # Phases
    # ------------------------------------------------------------------

    def list_phases(self, project_id: UUID) -> list[ChiffragePhase]:
        rows = (
            self._session.execute(
                select(ChiffragePhaseModel)
                .where(ChiffragePhaseModel.project_id == project_id)
                .order_by(ChiffragePhaseModel.position, ChiffragePhaseModel.created_at)
            )
            .scalars()
            .all()
        )
        return [r.to_entity() for r in rows]

    def phases_in_poste(self, poste_id: UUID) -> list[ChiffragePhase]:
        rows = (
            self._session.execute(
                select(ChiffragePhaseModel)
                .where(ChiffragePhaseModel.poste_id == poste_id)
                .order_by(ChiffragePhaseModel.position, ChiffragePhaseModel.created_at)
            )
            .scalars()
            .all()
        )
        return [r.to_entity() for r in rows]

    def find_phase(self, phase_id: UUID) -> Optional[ChiffragePhase]:
        orm = self._session.get(ChiffragePhaseModel, phase_id)
        return orm.to_entity() if orm is not None else None

    def phase_name_exists(self, poste_id: UUID, name: str, exclude_id: Optional[UUID] = None) -> bool:
        """Whether the poste already has a phase under this name, case-insensitively (same rule as shops)."""
        stmt = select(ChiffragePhaseModel.id).where(
            ChiffragePhaseModel.poste_id == poste_id,
            func.lower(ChiffragePhaseModel.name) == name.strip().lower(),
        )
        if exclude_id is not None:
            stmt = stmt.where(ChiffragePhaseModel.id != exclude_id)
        return self._session.execute(stmt).first() is not None

    def add_phase(self, phase: ChiffragePhase) -> None:
        self._flush_unique(
            ChiffragePhaseModel.from_entity(phase),
            ("uq_chiffrage_phases_poste_name", "chiffrage_phases.poste_id, chiffrage_phases.name"),
            PhaseAlreadyExistsError(f"Phase '{phase.name}' already exists in this poste."),
        )

    def save_phase(self, phase: ChiffragePhase) -> None:
        orm = self._session.get(ChiffragePhaseModel, phase.id)
        if orm is None:
            return
        orm.name = phase.name
        orm.position = phase.position
        orm.updated_at = phase.updated_at
        self._session.flush()

    def delete_phase(self, phase_id: UUID) -> None:
        orm = self._session.get(ChiffragePhaseModel, phase_id)
        if orm is None:
            return
        # Detach the articles here rather than leaning on ON DELETE SET NULL:
        # SQLite does not enforce foreign keys by default, so the cascade would
        # fire on Postgres and silently not in the test suite. The FK stays as a
        # backstop for rows written outside this path.
        self._session.execute(
            update(ChiffrageArticleModel).where(ChiffrageArticleModel.phase_id == phase_id).values(phase_id=None),
            execution_options={"synchronize_session": False},
        )
        self._session.delete(orm)
        self._session.flush()

    def max_phase_position(self, poste_id: UUID) -> int:
        value = self._session.execute(
            select(func.max(ChiffragePhaseModel.position)).where(ChiffragePhaseModel.poste_id == poste_id)
        ).scalar()
        return int(value) if value is not None else 0

    # ------------------------------------------------------------------
    # Stores
    # ------------------------------------------------------------------

    def stores_for_project(self, project_id: UUID) -> list[ChiffrageStore]:
        """Return the project's shops in display order."""
        rows = (
            self._session.execute(
                select(ChiffrageStoreModel)
                .where(ChiffrageStoreModel.project_id == project_id)
                .order_by(ChiffrageStoreModel.position, ChiffrageStoreModel.created_at)
            )
            .scalars()
            .all()
        )
        return [row.to_entity() for row in rows]

    def store_name_exists(self, project_id: UUID, name: str, exclude_id: Optional[UUID] = None) -> bool:
        """Whether the project already has a shop under this name, case-insensitively.

        Checked in the use-case so a duplicate returns a readable 409 instead of
        surfacing as the unique index's IntegrityError.
        """
        stmt = select(ChiffrageStoreModel.id).where(
            ChiffrageStoreModel.project_id == project_id,
            func.lower(ChiffrageStoreModel.name) == name.strip().lower(),
        )
        if exclude_id is not None:
            stmt = stmt.where(ChiffrageStoreModel.id != exclude_id)
        return self._session.execute(stmt).first() is not None

    def find_store(self, store_id: UUID) -> Optional[ChiffrageStore]:
        orm = self._session.get(ChiffrageStoreModel, store_id)
        return orm.to_entity() if orm is not None else None

    def add_store(self, store: ChiffrageStore) -> None:
        self._flush_unique(
            ChiffrageStoreModel.from_entity(store),
            ("uq_chiffrage_stores_project_name",),
            StoreAlreadyExistsError(f"This project already has a shop named '{store.name}'."),
        )

    def save_store(self, store: ChiffrageStore) -> None:
        orm = self._session.get(ChiffrageStoreModel, store.id)
        if orm is None:
            return
        orm.name = store.name
        orm.address = store.address
        orm.website_url = store.website_url
        orm.position = store.position
        orm.updated_at = store.updated_at
        self._session.flush()

    def rename_store_on_quotes(self, store_id: UUID, old_name: str, new_name: str) -> None:
        """Keep the readable shop name of this shop's prices in step with a rename.

        Only prices whose snapshot is still the old shop name follow; a price
        that names its own supplier keeps it.
        """
        self._session.execute(
            update(ChiffrageQuoteModel)
            .where(ChiffrageQuoteModel.store_id == store_id, ChiffrageQuoteModel.supplier_name == old_name)
            .values(supplier_name=new_name)
        )
        self._session.flush()

    def clear_store_from_quotes(self, store_id: UUID, snapshot_name: str) -> None:
        """Detach every price recorded at this shop, keeping the price itself.

        The FK is ON DELETE SET NULL, but relying on that alone would make the
        behaviour depend on the engine enforcing foreign keys — SQLite does not
        by default. Doing it explicitly means a deleted shop leaves the same
        state everywhere. A price with no supplier name of its own takes the
        shop's name: with neither a shop nor a name it would break the
        supplier check constraint and the delete would fail.
        """
        self._session.execute(
            update(ChiffrageQuoteModel)
            .where(ChiffrageQuoteModel.store_id == store_id)
            .values(
                store_id=None,
                supplier_name=func.coalesce(
                    func.nullif(func.trim(ChiffrageQuoteModel.supplier_name), ""), snapshot_name
                ),
            )
        )
        self._session.flush()

    def delete_store(self, store_id: UUID) -> None:
        orm = self._session.get(ChiffrageStoreModel, store_id)
        if orm is not None:
            self._session.delete(orm)
            self._session.flush()

    def max_store_position(self, project_id: UUID) -> int:
        value = self._session.execute(
            select(func.max(ChiffrageStoreModel.position)).where(ChiffrageStoreModel.project_id == project_id)
        ).scalar()
        return int(value) if value is not None else 0

    def project_id_for_store(self, store_id: UUID) -> Optional[UUID]:
        return self._session.execute(
            select(ChiffrageStoreModel.project_id).where(ChiffrageStoreModel.id == store_id)
        ).scalar_one_or_none()

    # ------------------------------------------------------------------
    # Units
    # ------------------------------------------------------------------

    def list_units(self, project_id: UUID) -> list[ChiffrageUnit]:
        rows = (
            self._session.execute(
                select(ChiffrageUnitModel)
                .where(ChiffrageUnitModel.project_id == project_id)
                .order_by(ChiffrageUnitModel.symbol)
            )
            .scalars()
            .all()
        )
        return [r.to_entity() for r in rows]

    def find_unit(self, unit_id: UUID) -> Optional[ChiffrageUnit]:
        orm = self._session.get(ChiffrageUnitModel, unit_id)
        return orm.to_entity() if orm is not None else None

    def unit_exists(self, project_id: UUID, symbol: str) -> bool:
        found = self._session.execute(
            select(ChiffrageUnitModel.id).where(
                ChiffrageUnitModel.project_id == project_id,
                ChiffrageUnitModel.symbol == symbol,
            )
        ).first()
        return found is not None

    def count_articles_with_unit(self, project_id: UUID, symbol: str) -> int:
        return int(
            self._session.execute(
                select(func.count())
                .select_from(ChiffrageArticleModel)
                .join(ChiffragePosteModel, ChiffrageArticleModel.poste_id == ChiffragePosteModel.id)
                .where(ChiffragePosteModel.project_id == project_id, ChiffrageArticleModel.unit == symbol)
            ).scalar_one()
        )

    def add_unit(self, unit: ChiffrageUnit) -> None:
        self._flush_unique(
            ChiffrageUnitModel.from_entity(unit),
            ("uq_chiffrage_units_project_symbol", "chiffrage_units.project_id, chiffrage_units.symbol"),
            UnitAlreadyExistsError(f"'{unit.symbol}' is already a unit of this project."),
        )

    def delete_unit(self, unit_id: UUID) -> None:
        orm = self._session.get(ChiffrageUnitModel, unit_id)
        if orm is not None:
            self._session.delete(orm)
            self._session.flush()

    # ------------------------------------------------------------------
    # Ownership resolution — a nested id must never leak across projects
    # ------------------------------------------------------------------

    def project_id_for_article(self, article_id: UUID) -> Optional[UUID]:
        return self._session.execute(
            select(ChiffragePosteModel.project_id)
            .join(ChiffrageArticleModel, ChiffrageArticleModel.poste_id == ChiffragePosteModel.id)
            .where(ChiffrageArticleModel.id == article_id)
        ).scalar_one_or_none()

    def library_products_with_image(self, product_ids: list[UUID], company_id: Optional[UUID]) -> set[UUID]:
        """One keyed query — never one lookup per article."""
        if not product_ids or company_id is None:
            return set()
        rows = (
            self._session.execute(
                select(BibliothequeProductModel.id).where(
                    BibliothequeProductModel.id.in_(product_ids),
                    BibliothequeProductModel.company_id == company_id,
                    BibliothequeProductModel.image_storage_key.is_not(None),
                )
            )
            .scalars()
            .all()
        )
        return set(rows)

    def company_id_for_project(self, project_id: UUID) -> Optional[UUID]:
        return self._session.execute(
            select(ProjectModel.company_id).where(ProjectModel.id == project_id)
        ).scalar_one_or_none()

    def company_id_for_supplier(self, supplier_id: UUID) -> Optional[UUID]:
        return self._session.execute(
            select(BibliothequeSupplierModel.company_id).where(BibliothequeSupplierModel.id == supplier_id)
        ).scalar_one_or_none()

    def company_id_for_library_product(self, product_id: UUID) -> Optional[UUID]:
        return self._session.execute(
            select(BibliothequeProductModel.company_id).where(BibliothequeProductModel.id == product_id)
        ).scalar_one_or_none()

    def project_id_for_quote(self, quote_id: UUID) -> Optional[UUID]:
        return self._session.execute(
            select(ChiffragePosteModel.project_id)
            .join(ChiffrageArticleModel, ChiffrageArticleModel.poste_id == ChiffragePosteModel.id)
            .join(ChiffrageQuoteModel, ChiffrageQuoteModel.article_id == ChiffrageArticleModel.id)
            .where(ChiffrageQuoteModel.id == quote_id)
        ).scalar_one_or_none()
