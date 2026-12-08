"""SQLAlchemy ORM model for companies table."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.infrastructure.database.models.base import Base


class CompanyModel(Base):
    """ORM model for companies.

    Stores shared legal entities managed by admins.
    Users attach to companies via invite tokens recorded in user_company_access.
    Sensitive fields (siret, tva_number, iban, bic) are stored raw here;
    masking is applied at the application layer read boundary.
    """

    __tablename__ = "companies"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    legal_name = Column(String(255), nullable=False)
    address = Column(Text, nullable=False)

    # Sensitive financial identifiers
    siret = Column(String(32), nullable=True)
    tva_number = Column(String(32), nullable=True)
    iban = Column(String(64), nullable=True)
    bic = Column(String(32), nullable=True)

    # Branding
    logo_url = Column(Text, nullable=True)

    # Billing defaults (per-company)
    default_payment_terms = Column(Text, nullable=True)
    prefix_override = Column(String(8), nullable=True)
    # Shared short code (8 chars, unique) used by the mobile app to join the company as a member.
    join_code = Column(String(16), nullable=True, unique=True)

    # ISO 3166-1 alpha-2 region used by app.domain.value_objects.phone_number
    # to resolve a national-format phone (e.g. "06 12 34 56 78") to E.164 for
    # this company's persons/company_persons rows. Ops-settable; defaults to
    # France, Folio's primary market.
    default_phone_region = Column(String(2), nullable=False, default="FR", server_default="FR")

    # Navigation sections the company hides for its members (list of section keys).
    hidden_sections = Column(JSON, nullable=False, default=list, server_default="[]")

    # Legal lines printed on NEW quotes and invoices (S3-BE-3, plan §4.3): registry keys of
    # app.domain.billing.legal_mentions plus "extra_lines". Data, not columns: a key the
    # accountant adds later needs no migration. {} = none filled.
    legal_mentions = Column(JSON, nullable=False, default=dict, server_default="{}")

    # "Mặc định khi trả lương" (S3-BE-2, po.md §2.2): the payment method preselected when
    # wages are paid (single dialog, phone pay sheets, "Trả cả tháng"). Null = nothing
    # preselected, as before. An archived (inactive) default counts as none, and archiving
    # it clears it. use_alter: payment_methods.company_id points back here, a cycle that
    # create_all / drop_all can only order with the key added by ALTER (inline on SQLite).
    default_payment_method_id = Column(
        UUID(as_uuid=True),
        ForeignKey(
            "payment_methods.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_companies_default_payment_method_id",
        ),
        nullable=True,
    )

    # Audit
    created_by = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # Relationships
    creator = relationship("UserModel", foreign_keys=[created_by])

    __table_args__ = (
        # NOTE: prefix_override format check (~ regex) is declared only in the
        # Alembic migration (ck_companies_prefix_override_format) because the
        # PostgreSQL ~ operator is not valid SQLite syntax. Omitting it here
        # prevents create_all() from failing in SQLite-backed test sessions.
        Index("ix_companies_legal_name", "legal_name"),
        Index("ix_companies_created_by", "created_by"),
    )

    def __repr__(self) -> str:
        return f"<Company {self.id} name={self.legal_name!r}>"
