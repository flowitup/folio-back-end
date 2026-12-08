"""Serialization helpers for companies infrastructure layer.

Converts between domain entities (Company, UserCompanyAccess) and their ORM
model counterparts. Kept in one module so both repositories share a single
source of truth for field mapping.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.domain.companies.company import Company
from app.domain.companies.user_company_access import UserCompanyAccess
from app.infrastructure.database.models.company import CompanyModel
from app.infrastructure.database.models.user_company_access import UserCompanyAccessModel


def _ensure_utc(dt: datetime | None) -> datetime | None:
    """Attach UTC timezone to naive datetimes returned by SQLite.

    SQLite does not store timezone info; DateTime(timezone=True) columns
    return naive datetimes on SQLite. Postgres returns aware datetimes.
    This helper normalises both so domain code can always compare safely.
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


# ---------------------------------------------------------------------------
# Company
# ---------------------------------------------------------------------------


def deserialize_company_orm(row: CompanyModel) -> Company:
    """Map CompanyModel → Company domain entity."""
    return Company(
        id=row.id,
        legal_name=row.legal_name,
        address=row.address,
        siret=row.siret,
        tva_number=row.tva_number,
        iban=row.iban,
        bic=row.bic,
        logo_url=row.logo_url,
        default_payment_terms=row.default_payment_terms,
        prefix_override=row.prefix_override,
        join_code=row.join_code,
        default_phone_region=row.default_phone_region or "FR",
        hidden_sections=tuple(row.hidden_sections or ()),
        legal_mentions=dict(row.legal_mentions or {}),
        created_by=row.created_by,
        created_at=_ensure_utc(row.created_at),
        updated_at=_ensure_utc(row.updated_at),
    )


def serialize_company_to_orm(company: Company, row: CompanyModel) -> None:
    """Write all mutable Company fields onto an existing ORM row (in-place)."""
    row.id = company.id
    row.legal_name = company.legal_name
    row.address = company.address
    row.siret = company.siret
    row.tva_number = company.tva_number
    row.iban = company.iban
    row.bic = company.bic
    row.logo_url = company.logo_url
    row.default_payment_terms = company.default_payment_terms
    row.prefix_override = company.prefix_override
    row.join_code = company.join_code
    row.default_phone_region = company.default_phone_region
    row.hidden_sections = list(company.hidden_sections)
    row.legal_mentions = dict(company.legal_mentions or {})
    row.created_by = company.created_by
    row.created_at = company.created_at
    row.updated_at = company.updated_at


# ---------------------------------------------------------------------------
# UserCompanyAccess
# ---------------------------------------------------------------------------


def deserialize_access_orm(row: UserCompanyAccessModel) -> UserCompanyAccess:
    """Map UserCompanyAccessModel → UserCompanyAccess domain entity."""
    return UserCompanyAccess(
        user_id=row.user_id,
        company_id=row.company_id,
        is_primary=row.is_primary,
        attached_at=_ensure_utc(row.attached_at),
        role=row.role,
    )


def serialize_access_to_orm(access: UserCompanyAccess, row: UserCompanyAccessModel) -> None:
    """Write all mutable UserCompanyAccess fields onto an existing ORM row (in-place)."""
    row.user_id = access.user_id
    row.company_id = access.company_id
    row.is_primary = access.is_primary
    row.attached_at = access.attached_at
    row.role = access.role
