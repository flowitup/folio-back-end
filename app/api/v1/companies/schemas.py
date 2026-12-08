"""Pydantic v2 request/response schemas for the companies API.

Strict mode (extra='forbid') enforced on all request schemas.
Logo URL validation uses SSRF-safe scheme + private-IP-block logic.
"""

from __future__ import annotations

import ipaddress
import socket
from decimal import Decimal
from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl, field_validator

from app.api.v1.numeric_bounds import positive_cents
from app.domain.companies.bank_details import compact_identifier, normalize_bic, normalize_iban
from app.domain.companies.masking import is_masked
from app.domain.billing.legal_mentions import normalize_legal_mentions
from app.domain.companies.sections import normalize_hidden_sections


class _StrictBase(BaseModel):
    model_config = {"extra": "forbid"}


# ---------------------------------------------------------------------------
# SSRF-safe logo URL validator (shared)
# ---------------------------------------------------------------------------


def _validate_logo_url(v: Optional[HttpUrl]) -> Optional[HttpUrl]:
    """Reject logo URLs that point to private / loopback IP ranges (SSRF guard).

    Allowed schemes: http, https only (HttpUrl already enforces this).
    Blocked: any hostname that resolves to RFC-1918, loopback, or link-local.
    We validate at the schema level; runtime re-validation is the caller's concern.
    """
    if v is None:
        return v
    host = v.host
    if host is None:
        raise ValueError("logo_url must have a valid hostname")
    # N8: HttpUrl already enforces http/https scheme; redundant check removed.
    # M5 (DNS-rebinding): BE validates once at save time. The BE does fetch the URL
    # later, when the billing PDF renderer embeds the logo: it resolves the host again
    # there, requires every address to be global and connects to that vetted address
    # (every redirect hop too, _fetch_logo), so a changed answer cannot reach inside.
    # Attempt to resolve hostname; catch all DNS errors gracefully
    try:
        addrs = socket.getaddrinfo(host, None)
    except socket.gaierror:
        # Cannot resolve — reject to be safe
        raise ValueError(f"logo_url hostname {host!r} could not be resolved")
    for _family, _type, _proto, _canonname, sockaddr in addrs:
        ip_str = sockaddr[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ValueError(
                f"logo_url resolves to a private/reserved IP address ({ip_str}); "
                "only public IP addresses are allowed"
            )
    return v


def _validate_iban(v: Optional[str]) -> Optional[str]:
    """Normalise and check an IBAN; an empty string (clear) and None (unchanged) pass through."""
    return normalize_iban(v) if v else v


def _validate_bic(v: Optional[str]) -> Optional[str]:
    return normalize_bic(v) if v else v


def _compact_identifier(v):
    """SIRET and TVA as printed ("552 100 554 00025", "fr40552100554") are checked and stored
    compact, as IBAN and BIC are."""
    return compact_identifier(v) if isinstance(v, str) else v


def _reject_blank(v: Optional[str]) -> Optional[str]:
    """A name or address of spaces only is as empty as ''."""
    if v is not None and not v.strip():
        raise ValueError("must not be blank")
    return v


# ---------------------------------------------------------------------------
# Company request schemas
# ---------------------------------------------------------------------------


class CreateCompanyRequest(_StrictBase):
    """Request body for POST /companies (admin)."""

    legal_name: str = Field(..., min_length=1, max_length=255)
    address: str = Field(..., min_length=1, max_length=2000)
    siret: Optional[str] = Field(None, pattern=r"^\d{14}$")
    tva_number: Optional[str] = Field(None, pattern=r"^[A-Z0-9]{2,16}$")
    iban: Optional[str] = Field(None, max_length=64)
    bic: Optional[str] = Field(None, max_length=64)
    logo_url: Optional[HttpUrl] = None
    default_payment_terms: Optional[str] = Field(None, max_length=500)
    prefix_override: Optional[str] = Field(None, pattern=r"^[A-Z0-9]{1,8}$")
    # The creator's UI language (fr / en / vi, a tag like "fr-FR" is accepted): the
    # default labor roles are named in it. Absent: the Accept-Language header decides.
    locale: Optional[str] = Field(None, max_length=35)

    @field_validator("siret", "tva_number", mode="before")
    @classmethod
    def compact_identifiers(cls, v):
        return _compact_identifier(v)

    @field_validator("legal_name", "address", mode="after")
    @classmethod
    def reject_blank(cls, v: Optional[str]) -> Optional[str]:
        return _reject_blank(v)

    @field_validator("logo_url", mode="after")
    @classmethod
    def validate_logo_url(cls, v: Optional[HttpUrl]) -> Optional[HttpUrl]:
        return _validate_logo_url(v)

    @field_validator("iban", mode="after")
    @classmethod
    def validate_iban(cls, v: Optional[str]) -> Optional[str]:
        return _validate_iban(v)

    @field_validator("bic", mode="after")
    @classmethod
    def validate_bic(cls, v: Optional[str]) -> Optional[str]:
        return _validate_bic(v)


class UpdateCompanyRequest(_StrictBase):
    """Request body for PUT /companies/<id> (admin).

    All fields optional; extra='forbid' prevents sending id/created_by/timestamps.
    """

    legal_name: Optional[str] = Field(None, min_length=1, max_length=255)
    address: Optional[str] = Field(None, min_length=1, max_length=2000)
    siret: Optional[str] = Field(None, pattern=r"^\d{14}$")
    tva_number: Optional[str] = Field(None, pattern=r"^[A-Z0-9]{2,16}$")
    iban: Optional[str] = Field(None, max_length=64)
    bic: Optional[str] = Field(None, max_length=64)
    logo_url: Optional[HttpUrl] = None
    default_payment_terms: Optional[str] = Field(None, max_length=500)
    prefix_override: Optional[str] = Field(None, pattern=r"^[A-Z0-9]{1,8}$")
    # Sections hidden from every member's navigation; [] shows all, absent leaves unchanged.
    hidden_sections: Optional[list[str]] = None
    # "Mặc định khi trả lương" (S3-BE-2, po.md §2.2): an active payment method of this
    # company; an explicit null clears it, an absent key leaves it unchanged.
    default_payment_method_id: Optional[UUID] = None
    # Legal lines on NEW quotes and invoices (S3-BE-3, plan §4.3): registry keys and
    # "extra_lines" only. The object replaces every line ({} clears them); absent or null
    # leaves them unchanged. A value over its maximum length is refused, never cut.
    legal_mentions: Optional[dict[str, Any]] = None

    @field_validator("hidden_sections", mode="after")
    @classmethod
    def validate_hidden_sections(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        if v is not None:
            normalize_hidden_sections(v)
        return v

    @field_validator("legal_mentions", mode="after")
    @classmethod
    def validate_legal_mentions(cls, v: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        return None if v is None else normalize_legal_mentions(v)

    @field_validator("siret", "tva_number", "iban", "bic", mode="before")
    @classmethod
    def masked_means_unchanged(cls, v):
        # A form seeded from the masked read sends "····0189" back; treat it as
        # "leave unchanged" instead of failing the SIRET/TVA pattern or storing it.
        return None if isinstance(v, str) and is_masked(v) else v

    @field_validator("siret", "tva_number", mode="before")
    @classmethod
    def compact_identifiers(cls, v):
        # Commutes with masked_means_unchanged: compacting leaves a mask a mask.
        return _compact_identifier(v)

    @field_validator("legal_name", "address", mode="after")
    @classmethod
    def reject_blank(cls, v: Optional[str]) -> Optional[str]:
        return _reject_blank(v)

    @field_validator("logo_url", mode="after")
    @classmethod
    def validate_logo_url(cls, v: Optional[HttpUrl]) -> Optional[HttpUrl]:
        return _validate_logo_url(v)

    @field_validator("iban", mode="after")
    @classmethod
    def validate_iban(cls, v: Optional[str]) -> Optional[str]:
        return _validate_iban(v)

    @field_validator("bic", mode="after")
    @classmethod
    def validate_bic(cls, v: Optional[str]) -> Optional[str]:
        return _validate_bic(v)


# ---------------------------------------------------------------------------
# Company membership request schemas (join code)
# ---------------------------------------------------------------------------


class JoinCompanyRequest(_StrictBase):
    """Request body for POST /companies/join (shared join code, member role)."""

    code: str = Field(..., min_length=4, max_length=32)


class CompanySummary(_StrictBase):
    """Minimal company reference nested in other responses (id + display name only)."""

    id: UUID
    legal_name: str


class AttachedUserRow(_StrictBase):
    """One row of GET /companies/<id>/attached-users.

    Access fields come from the use case; `email` / `display_name` / `phone`
    are joined from `users` so clients can render the member list directly.
    `companies` (D4) lists the target's OWN attachments intersected with the
    companies the CALLER administers — never a company the caller cannot
    manage, so this can never leak cross-tenant membership.
    `assigned_project_ids` lists this company's projects the user is
    assigned to: the directory only carries it for people who have a
    `company_persons` profile, so an account attached without one would
    otherwise look unassigned.
    """

    user_id: UUID
    company_id: UUID
    role: str
    is_primary: bool
    attached_at: datetime
    email: Optional[str] = None
    display_name: Optional[str] = None
    phone: Optional[str] = None
    # False for a deactivated or erased account, so pickers can leave it out.
    is_active: Optional[bool] = None
    companies: list[CompanySummary] = Field(default_factory=list)
    assigned_project_ids: list[UUID] = Field(default_factory=list)


class AttachedUsersListResponse(_StrictBase):
    items: list[AttachedUserRow]
    total: int


class AttachUserToCompanyResponse(_StrictBase):
    """Response of POST /companies/<id>/access/<user_id>.

    Same shape whether the call created the row or found the user already
    attached (idempotent) — the current state of the access row either way.
    """

    user_id: UUID
    company_id: UUID
    role: str
    is_primary: bool
    attached_at: datetime


class JoinCodeResponse(_StrictBase):
    """Response of POST /companies/<id>/join-code."""

    join_code: str


# ---------------------------------------------------------------------------
# User-company request schemas
# ---------------------------------------------------------------------------


class SetPrimaryCompanyRequest(_StrictBase):
    """Request body for PUT /users/me/primary-company."""

    company_id: UUID


# ---------------------------------------------------------------------------
# Member onboarding request schemas (Phase 2 onboarding slice)
# ---------------------------------------------------------------------------


class AddMemberByPhoneRequest(_StrictBase):
    """Request body for POST /companies/<id>/members.

    ``person_id`` lets the caller resend the request after a 409
    (several un-linked candidates matched the phone) to pick one explicitly.
    """

    phone: str = Field(..., min_length=1, max_length=50)
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    # Not pattern-restricted to member|manager here: 'admin' (and anything
    # else invalid) is rejected by the use case with a 400 business error
    # (AdminRoleNotAssignableError), not a 422 schema error.
    role: str = Field(default="member", min_length=1, max_length=20)
    person_id: Optional[UUID] = None


class UpdateMemberPayDefaultsRequest(_StrictBase):
    """Request body for PATCH /companies/<id>/members/<person_id>.

    Both fields are optional and nullable, and the two cases are NOT the same:
    an absent key leaves the stored value untouched, while an explicit ``null``
    clears it. The route reads ``model_fields_set`` to tell them apart, so the
    default here is only what an absent key deserializes to.
    """

    # Numeric(10, 2) on the column: 8 integer digits, 2 decimals. A rate of 0
    # is rejected rather than stored — "free" is not a default worth inheriting,
    # and CreateWorkerUseCase would refuse it anyway.
    default_daily_rate: Optional[Decimal] = Field(default=None, gt=0, le=Decimal("99999999.99"))
    labor_role_id: Optional[UUID] = None

    @field_validator("default_daily_rate")
    @classmethod
    def round_to_cents(cls, v: Optional[Decimal]) -> Optional[Decimal]:
        # Rounded before the "> 0" rule applies: 0.004 passed it and was then stored as 0.00.
        return positive_cents(v)


class ImportMembersRequest(_StrictBase):
    """Request body for POST /companies/<id>/members/import."""

    from_company_id: UUID
    person_ids: list[UUID] = Field(..., min_length=1, max_length=200)
