"""Pydantic v2 request/response schemas for the billing API.

Strict mode (extra='forbid') enforced on all schemas to reject unknown fields.
Decimal is used for all monetary / rate values to avoid float precision issues.
"""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, HttpUrl, field_validator, model_validator

from app.api.v1.date_bounds import BusinessDate
from app.domain.billing.value_objects import check_line_decimal


class _StrictBase(BaseModel):
    model_config = {"extra": "forbid"}


# ---------------------------------------------------------------------------
# Shared sub-schema
# ---------------------------------------------------------------------------


class ItemSchema(_StrictBase):
    """A single line item used in create / update / template schemas."""

    description: str = Field(..., min_length=1, max_length=5000)
    quantity: Decimal = Field(..., gt=Decimal("0"), le=Decimal("9999999"))
    unit_price: Decimal = Field(..., ge=Decimal("0"), le=Decimal("999999999"))
    vat_rate: Decimal = Field(..., ge=Decimal("0"), le=Decimal("100"))
    category: Optional[str] = Field(None, max_length=120)

    # Lines are stored as text and written out digit by digit by the PDF and xlsx.
    _bounded = field_validator("quantity", "unit_price", "vat_rate")(check_line_decimal)


# ---------------------------------------------------------------------------
# Billing document request schemas
# ---------------------------------------------------------------------------


class CreateBillingDocumentRequest(_StrictBase):
    """Request body for POST /billing-documents."""

    kind: Literal["devis", "facture"]
    recipient_name: str = Field(..., min_length=1, max_length=255)
    items: list[ItemSchema] = Field(..., min_length=1, max_length=200)
    company_id: UUID  # required — legacy CompanyProfile fallback removed in phase 05
    project_id: Optional[UUID] = None
    recipient_address: Optional[str] = Field(None, max_length=500)
    recipient_email: Optional[EmailStr] = None
    recipient_siret: Optional[str] = Field(None, max_length=32)
    notes: Optional[str] = Field(None, max_length=2000)
    terms: Optional[str] = Field(None, max_length=2000)
    signature_block_text: Optional[str] = Field(None, max_length=500)
    validity_until: Optional[BusinessDate] = None
    payment_due_date: Optional[BusinessDate] = None
    payment_terms: Optional[str] = Field(None, max_length=500)
    issue_date: Optional[BusinessDate] = None


class UpdateBillingDocumentRequest(_StrictBase):
    """Request body for PUT /billing-documents/<id>.

    Fields immutable after creation are intentionally absent:
    kind, document_number, status, source_devis_id, and all issuer_* fields.
    Any attempt to send them will be rejected by extra='forbid'.
    """

    recipient_name: Optional[str] = Field(None, min_length=1, max_length=255)
    items: Optional[list[ItemSchema]] = Field(None, max_length=200)
    project_id: Optional[UUID] = None
    recipient_address: Optional[str] = Field(None, max_length=500)
    recipient_email: Optional[EmailStr] = None
    recipient_siret: Optional[str] = Field(None, max_length=32)
    notes: Optional[str] = Field(None, max_length=2000)
    terms: Optional[str] = Field(None, max_length=2000)
    signature_block_text: Optional[str] = Field(None, max_length=500)
    validity_until: Optional[BusinessDate] = None
    payment_due_date: Optional[BusinessDate] = None
    payment_terms: Optional[str] = Field(None, max_length=500)
    issue_date: Optional[BusinessDate] = None


class UpdateStatusRequest(_StrictBase):
    """Request body for PATCH /billing-documents/<id>/status."""

    new_status: Literal["draft", "sent", "accepted", "rejected", "expired", "paid", "overdue", "cancelled"]


class CloneRequest(_StrictBase):
    """Optional body for POST /billing-documents/<id>/clone."""

    override_kind: Optional[Literal["devis", "facture"]] = None
    company_id: Optional[UUID] = None  # None → inherit from source document


class ConvertRequest(_StrictBase):
    """Optional body for POST /billing-documents/<id>/convert-to-facture.

    Both fields are optional — empty body {} is accepted.
    """

    payment_due_date: Optional[BusinessDate] = None
    payment_terms: Optional[str] = Field(None, max_length=500)
    company_id: Optional[UUID] = None  # None → inherit from source document


class ApplyTemplateRequest(_StrictBase):
    """Body for POST /billing-documents/from-template/<template_id>."""

    recipient_name: str = Field(..., min_length=1, max_length=255)
    company_id: Optional[UUID] = None  # None → resolved to caller's primary company
    # Same cap as a document's address, so the created document can be saved again.
    recipient_address: Optional[str] = Field(None, max_length=500)
    recipient_email: Optional[EmailStr] = None
    recipient_siret: Optional[str] = Field(None, max_length=32)
    project_id: Optional[UUID] = None
    issue_date: Optional[BusinessDate] = None


class ImportBillingDocumentRequest(_StrictBase):
    """Request body for POST /billing-documents/import.

    Strict mode (extra='forbid'). All fields same as CreateBillingDocumentRequest
    plus mandatory document_number + status, and optional created_at.
    """

    kind: Literal["devis", "facture"]
    recipient_name: str = Field(..., min_length=1, max_length=255)
    items: list[ItemSchema] = Field(..., min_length=1, max_length=200)
    company_id: UUID  # required
    document_number: str = Field(..., min_length=1, max_length=32)
    status: Literal["draft", "sent", "paid", "cancelled"]
    project_id: Optional[UUID] = None
    recipient_address: Optional[str] = Field(None, max_length=500)
    recipient_email: Optional[EmailStr] = None
    recipient_siret: Optional[str] = Field(None, max_length=32)
    notes: Optional[str] = Field(None, max_length=2000)
    terms: Optional[str] = Field(None, max_length=2000)
    signature_block_text: Optional[str] = Field(None, max_length=500)
    validity_until: Optional[BusinessDate] = None
    payment_due_date: Optional[BusinessDate] = None
    payment_terms: Optional[str] = Field(None, max_length=500)
    issue_date: Optional[BusinessDate] = None
    created_at: Optional[datetime] = None  # preserve historical timestamp

    @model_validator(mode="after")
    def _status_fits_kind(self) -> "ImportBillingDocumentRequest":
        # A devis is never paid or cancelled: such a quote would show an unknown
        # status and have no way out of it (no transition leaves those states).
        if self.kind == "devis" and self.status not in _IMPORT_DEVIS_STATUSES:
            raise ValueError(
                f"status '{self.status}' is not valid for a devis; use one of: " + ", ".join(_IMPORT_DEVIS_STATUSES)
            )
        return self


_IMPORT_DEVIS_STATUSES = ("draft", "sent")


# ---------------------------------------------------------------------------
# Template request schemas
# ---------------------------------------------------------------------------


def _vat_rate_cents(value: Optional[Decimal]) -> Optional[Decimal]:
    """Round to the 2 decimals the Numeric(5, 2) column keeps, so the response shows what is stored."""
    return None if value is None else value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class CreateTemplateRequest(_StrictBase):
    """Request body for POST /billing-document-templates."""

    kind: Literal["devis", "facture"]
    name: str = Field(..., min_length=1, max_length=120)
    # Same caps as a document's lines, notes and terms, so a template always makes a savable document.
    items: list[ItemSchema] = Field(default_factory=list, max_length=200)
    notes: Optional[str] = Field(None, max_length=2000)
    terms: Optional[str] = Field(None, max_length=2000)
    default_vat_rate: Optional[Decimal] = Field(None, ge=Decimal("0"), le=Decimal("100"))
    # Phase 2: explicit target company (must be one the caller administers).
    # Omitted → falls back to the caller's own admin company, if any.
    company_id: Optional[str] = None

    _round_vat = field_validator("default_vat_rate")(_vat_rate_cents)


class UpdateTemplateRequest(_StrictBase):
    """Request body for PUT /billing-document-templates/<id>."""

    name: Optional[str] = Field(None, min_length=1, max_length=120)
    items: Optional[list[ItemSchema]] = Field(None, max_length=200)
    notes: Optional[str] = Field(None, max_length=2000)
    terms: Optional[str] = Field(None, max_length=2000)
    default_vat_rate: Optional[Decimal] = Field(None, ge=Decimal("0"), le=Decimal("100"))

    _round_vat = field_validator("default_vat_rate")(_vat_rate_cents)


# ---------------------------------------------------------------------------
# Company profile request schema
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Activity suggestions schemas (phase 04)
# ---------------------------------------------------------------------------


class ActivitySuggestionsQuery(_StrictBase):
    """Query parameters for GET /billing-documents/activity-suggestions."""

    category: Optional[str] = Field(None, max_length=120)
    q: Optional[str] = Field(None, max_length=200)
    limit: int = Field(20, ge=1, le=100)


class UpsertCompanyProfileRequest(_StrictBase):
    """Request body for PUT /company-profile."""

    legal_name: str = Field(..., min_length=1, max_length=255)
    address: str = Field(..., min_length=1)
    siret: Optional[str] = None
    tva_number: Optional[str] = None
    iban: Optional[str] = None
    bic: Optional[str] = None
    logo_url: Optional[HttpUrl] = None
    default_payment_terms: Optional[str] = Field(None, max_length=500)
    prefix_override: Optional[str] = Field(None, pattern=r"^[A-Z0-9]{1,8}$", max_length=8)


# ---------------------------------------------------------------------------
# GET /projects/<id>/billing-documents — the list answer (S3-BE-11, wave 2)
# ---------------------------------------------------------------------------


class ProjectBillingDocumentItemSchema(BaseModel):
    """One document of the site list. Amounts in euros on the cent; dates ISO."""

    id: str
    kind: str
    document_number: str
    status: str
    issue_date: str
    recipient_name: str
    total_ht: float
    total_ttc: float
    payment_due_date: Optional[str] = Field(
        None, description="The facture's due date; null for a devis or without one."
    )
    overdue_days: Optional[int] = Field(
        None,
        description=(
            "Whole days past the due date of an unpaid facture (sent or overdue) on the business day "
            "(Europe/Paris), the rule of the company overview's client_owed.overdue; null when not overdue. "
            "Clients print it and never compare the date with their own clock."
        ),
    )


class NotYetInvoicedSchema(BaseModel):
    """Q3 "Chưa lập hóa đơn" with the two parts of its rule line (TTC, design gate C4):
    ``amount`` = max(``accepted_total`` − ``invoiced_total``, 0). ``accepted_total`` = the
    accepted devis; ``invoiced_total`` = the factures not cancelled (draft, sent, overdue,
    paid). The client prints the three and computes none."""

    accepted_total: float
    invoiced_total: float
    amount: float


class DocumentStepSchema(BaseModel):
    """One step of the documents line: how many documents and their TTC total on the cent."""

    count: int
    total: float


class ProjectBillingDocumentsSummarySchema(BaseModel):
    """The site's documents by step (design gate C5), the same function as the company overview's
    ``totals.documents``: accepted devis, then the factures by step; "sent_not_due" and "overdue"
    together are what the client still owes, overdue on the business day (Europe/Paris)."""

    accepted_quotes: DocumentStepSchema
    draft: DocumentStepSchema
    sent_not_due: DocumentStepSchema
    overdue: DocumentStepSchema
    paid: DocumentStepSchema
    cancelled: DocumentStepSchema
    as_of: str = Field(
        ...,
        description=(
            "The business day (Europe/Paris, 'YYYY-MM-DD') the steps and each item's overdue_days are "
            "read on: the same day and the same name as labor-owed-workers' as_of. Clients print it "
            "('đến {ngày}') and never their own clock."
        ),
    )


class ProjectBillingDocumentListResponse(BaseModel):
    """The documents of a site the caller may open. ``not_yet_invoiced`` is present only for
    an administrator of the site's company (or platform ops), null when the site has no
    accepted devis; absent for anyone else (no client-invoice figure)."""

    billing_documents: list[ProjectBillingDocumentItemSchema]
    not_yet_invoiced: Optional[NotYetInvoicedSchema] = None
    summary: Optional[ProjectBillingDocumentsSummarySchema] = None
