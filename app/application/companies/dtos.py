"""DTOs (frozen dataclasses) for the companies application layer.

Input DTOs: carry caller-supplied data into use-cases.
Response DTOs: carry serialisation-friendly data out of use-cases.

No Pydantic here — Pydantic is the API boundary concern (phase 04).
Sensitive fields (siret, tva_number, iban, bic) are masked by use-cases
before populating CompanyResponse when the caller is not an admin.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional
from uuid import UUID

from app.domain.companies.company import Company
from app.domain.companies.user_company_access import UserCompanyAccess


# ---------------------------------------------------------------------------
# Company input DTOs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CreateCompanyInput:
    """Input for CreateCompanyUseCase.

    caller_id is the admin user creating the company.
    All other fields map to Company entity fields.
    """

    caller_id: UUID
    legal_name: str
    address: str
    siret: Optional[str] = None
    tva_number: Optional[str] = None
    iban: Optional[str] = None
    bic: Optional[str] = None
    logo_url: Optional[str] = None
    default_payment_terms: Optional[str] = None
    prefix_override: Optional[str] = None
    # UI language of the creator (fr/en/vi): names the default labor roles.
    locale: Optional[str] = None


@dataclass(frozen=True)
class UpdateCompanyInput:
    """Input for UpdateCompanyUseCase — all fields optional except id."""

    id: UUID
    caller_id: UUID
    legal_name: Optional[str] = None
    address: Optional[str] = None
    siret: Optional[str] = None
    tva_number: Optional[str] = None
    iban: Optional[str] = None
    bic: Optional[str] = None
    logo_url: Optional[str] = None
    default_payment_terms: Optional[str] = None
    prefix_override: Optional[str] = None
    # None leaves the list unchanged; [] shows every section again.
    hidden_sections: Optional[list[str]] = None
    # Legal lines on NEW quotes and invoices (S3-BE-3). None leaves them unchanged; the
    # object sent replaces them all ({} clears every line).
    legal_mentions: Optional[dict] = None
    # Optional fields the caller explicitly sent as null: stored as NULL. A None
    # field above that is not listed here is left unchanged.
    clear_fields: frozenset[str] = frozenset()


# ---------------------------------------------------------------------------
# User-company access DTOs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SetPrimaryCompanyInput:
    """Input for SetPrimaryCompanyUseCase."""

    user_id: UUID
    company_id: UUID


@dataclass(frozen=True)
class SetMemberRoleInput:
    """Input for SetMemberRoleUseCase (admin promotes/demotes a company member)."""

    caller_id: UUID
    company_id: UUID
    user_id: UUID  # the member whose role is being changed
    role: str  # admin | member


@dataclass(frozen=True)
class DetachCompanyInput:
    """Input for DetachCompanyUseCase."""

    user_id: UUID
    company_id: UUID


@dataclass(frozen=True)
class BootAttachedUserInput:
    """Input for BootAttachedUserUseCase (admin removes a user from a company)."""

    caller_id: UUID
    company_id: UUID
    target_user_id: UUID


@dataclass(frozen=True)
class AttachUserToCompanyInput:
    """Input for AttachUserToCompanyUseCase (admin attaches an existing user to a company)."""

    caller_id: UUID
    company_id: UUID
    target_user_id: UUID


# ---------------------------------------------------------------------------
# List / get inputs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ListAllCompaniesInput:
    """Input for ListAllCompaniesUseCase (admin paginated list)."""

    caller_id: UUID
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True)
class GetCompanyInput:
    """Input for GetCompanyUseCase."""

    caller_id: UUID
    company_id: UUID
    is_admin: bool = False  # pre-resolved by API layer from caller's token


@dataclass(frozen=True)
class ListAttachedUsersInput:
    """Input for ListAttachedUsersUseCase (admin view of a company's users).

    limit/offset: H5 pagination (default 50, max 200 enforced at API layer).
    """

    caller_id: UUID
    company_id: UUID
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True)
class ListAttachedUsersResult:
    """Paginated result for ListAttachedUsersUseCase."""

    items: list  # list[UserCompanyAccessResponse] — forward-ref avoided
    total: int


# ---------------------------------------------------------------------------
# Response DTOs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CompanyResponse:
    """Serialisable company.

    Sensitive fields (siret, tva_number, iban, bic) may be masked when the
    caller is not an admin. Use-cases apply mask_company() before calling
    CompanyResponse.from_entity().
    """

    id: UUID
    legal_name: str
    address: str
    created_by: UUID
    created_at: datetime
    updated_at: datetime
    siret: Optional[str] = None
    tva_number: Optional[str] = None
    iban: Optional[str] = None
    bic: Optional[str] = None
    logo_url: Optional[str] = None
    default_payment_terms: Optional[str] = None
    prefix_override: Optional[str] = None
    # Only serialised for superadmins (see routes._company_to_dict).
    join_code: Optional[str] = None
    hidden_sections: list[str] = field(default_factory=list)
    # S3-BE-3: the company's legal lines (registry keys with a value, then extra_lines).
    legal_mentions: dict = field(default_factory=dict)

    @staticmethod
    def from_entity(company: Company) -> "CompanyResponse":
        """Build response DTO from a (possibly already masked) domain entity."""
        return CompanyResponse(
            id=company.id,
            legal_name=company.legal_name,
            address=company.address,
            created_by=company.created_by,
            created_at=company.created_at,
            updated_at=company.updated_at,
            siret=company.siret,
            tva_number=company.tva_number,
            iban=company.iban,
            bic=company.bic,
            logo_url=company.logo_url,
            default_payment_terms=company.default_payment_terms,
            prefix_override=company.prefix_override,
            join_code=company.join_code,
            hidden_sections=list(company.hidden_sections),
            legal_mentions=dict(company.legal_mentions or {}),
        )


@dataclass(frozen=True)
class UserCompanyAccessResponse:
    """Serialisable user-company access row."""

    user_id: UUID
    company_id: UUID
    is_primary: bool
    attached_at: datetime
    role: str = "member"

    @staticmethod
    def from_entity(access: UserCompanyAccess) -> "UserCompanyAccessResponse":
        """Build response DTO from a domain entity."""
        return UserCompanyAccessResponse(
            user_id=access.user_id,
            company_id=access.company_id,
            is_primary=access.is_primary,
            attached_at=access.attached_at,
            role=access.role,
        )


@dataclass(frozen=True)
class MyCompanyResponse:
    """Combined Company + UserCompanyAccess for a user's own company list."""

    company: CompanyResponse
    access: UserCompanyAccessResponse


@dataclass(frozen=True)
class ListMyCompaniesResult:
    """Result of ListMyCompaniesUseCase."""

    items: list[MyCompanyResponse]


@dataclass(frozen=True)
class ListAllCompaniesResult:
    """Result of ListAllCompaniesUseCase (admin)."""

    items: list[CompanyResponse]
    total: int


@dataclass(frozen=True)
class NewMemberEvent:
    """One derived `company_events[]` row for GET /notifications (admins only).

    Surfaces a member attached in the last 7 days with no project assignment
    yet in that company (see `ListNewMembersUseCase`).
    """

    user_id: UUID
    display_name: str
    company_id: UUID
    attached_at: datetime
