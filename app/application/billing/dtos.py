"""DTOs (frozen dataclasses) for the billing application layer.

Input DTOs: carry caller-supplied data into use-cases.
Response DTOs: carry serialisation-friendly data out of use-cases.

No Pydantic here — Pydantic is the API boundary concern (phase 04).
Decimal stays as Decimal throughout; callers quantize at their boundary.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID

from app.domain.billing.document import BillingDocument
from app.domain.billing.enums import BillingDocumentKind, BillingDocumentStatus
from app.domain.billing.receivables import NotYetInvoiced
from app.domain.billing.receivables import overdue_days as _overdue_days
from app.domain.billing.template import BillingDocumentTemplate

# ---------------------------------------------------------------------------
# Shared sub-input
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ItemInput:
    """A single line item supplied by the caller."""

    description: str
    quantity: Decimal
    unit_price: Decimal
    vat_rate: Decimal  # percent, e.g. Decimal("20")
    category: Optional[str] = None


# ---------------------------------------------------------------------------
# Document input DTOs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CreateBillingDocumentInput:
    """Input for CreateBillingDocumentUseCase."""

    user_id: UUID
    kind: BillingDocumentKind
    recipient_name: str
    items: list[ItemInput]
    company_id: Optional[UUID] = None
    project_id: Optional[UUID] = None
    recipient_address: Optional[str] = None
    recipient_email: Optional[str] = None
    recipient_siret: Optional[str] = None
    notes: Optional[str] = None
    terms: Optional[str] = None
    signature_block_text: Optional[str] = None
    validity_until: Optional[date] = None  # devis; defaults to issue_date+30
    payment_due_date: Optional[date] = None  # facture; defaults to issue_date+30
    payment_terms: Optional[str] = None  # facture; defaults to company profile
    issue_date: Optional[date] = None  # defaults to today


@dataclass(frozen=True)
class ImportBillingDocumentInput:
    """Input for ImportBillingDocumentUseCase.

    Mirrors CreateBillingDocumentInput but with a mandatory pre-supplied
    document_number, explicit status, and optional created_at for historical import.
    """

    user_id: UUID
    kind: BillingDocumentKind
    recipient_name: str
    items: list[ItemInput]
    document_number: str  # verbatim, 1..32 chars
    status: BillingDocumentStatus
    company_id: Optional[UUID] = None
    project_id: Optional[UUID] = None
    recipient_address: Optional[str] = None
    recipient_email: Optional[str] = None
    recipient_siret: Optional[str] = None
    notes: Optional[str] = None
    terms: Optional[str] = None
    signature_block_text: Optional[str] = None
    validity_until: Optional[date] = None
    payment_due_date: Optional[date] = None
    payment_terms: Optional[str] = None
    issue_date: Optional[date] = None
    created_at: Optional[datetime] = None  # preserve historical timestamp


@dataclass(frozen=True)
class UpdateBillingDocumentInput:
    """Input for UpdateBillingDocumentUseCase — all fields optional except id."""

    id: UUID
    user_id: UUID
    recipient_name: Optional[str] = None
    recipient_address: Optional[str] = None
    recipient_email: Optional[str] = None
    recipient_siret: Optional[str] = None
    items: Optional[list[ItemInput]] = None
    notes: Optional[str] = None
    terms: Optional[str] = None
    signature_block_text: Optional[str] = None
    validity_until: Optional[date] = None
    payment_due_date: Optional[date] = None
    payment_terms: Optional[str] = None
    project_id: Optional[UUID] = None
    issue_date: Optional[date] = None
    # Tri-state: True means caller explicitly set project_id (even if None to unlink).
    # False means the field was omitted — do not touch project_id on the document.
    update_project_id: bool = False
    # Optional fields the caller explicitly sent as null: they are cleared, while
    # an omitted field is left unchanged. Only CLEARABLE_BILLING_FIELDS apply.
    cleared: frozenset[str] = frozenset()


CLEARABLE_BILLING_FIELDS = frozenset(
    {
        "recipient_address",
        "recipient_email",
        "recipient_siret",
        "notes",
        "terms",
        "signature_block_text",
        "validity_until",
        "payment_due_date",
        "payment_terms",
    }
)


@dataclass(frozen=True)
class CloneBillingDocumentInput:
    """Input for CloneBillingDocumentUseCase."""

    source_id: UUID
    user_id: UUID
    override_kind: Optional[BillingDocumentKind] = None  # None = same kind as source
    company_id: Optional[UUID] = None  # None → use source doc's company_id


@dataclass(frozen=True)
class ConvertDevisToFactureInput:
    """Input for ConvertDevisToFactureUseCase."""

    source_devis_id: UUID
    user_id: UUID
    payment_due_date: Optional[date] = None
    payment_terms: Optional[str] = None
    company_id: Optional[UUID] = None  # None → use source doc's company_id


@dataclass(frozen=True)
class UpdateStatusInput:
    """Input for UpdateBillingDocumentStatusUseCase."""

    id: UUID
    user_id: UUID
    new_status: BillingDocumentStatus


# ---------------------------------------------------------------------------
# Template input DTOs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CreateTemplateInput:
    """Input for CreateTemplateUseCase."""

    user_id: UUID
    kind: BillingDocumentKind
    name: str
    items: list[ItemInput] = field(default_factory=list)
    notes: Optional[str] = None
    terms: Optional[str] = None
    default_vat_rate: Optional[Decimal] = None
    company_id: Optional[UUID] = None


@dataclass(frozen=True)
class UpdateTemplateInput:
    """Input for UpdateTemplateUseCase — all fields optional except id."""

    id: UUID
    user_id: UUID
    name: Optional[str] = None
    items: Optional[list[ItemInput]] = None
    notes: Optional[str] = None
    terms: Optional[str] = None
    default_vat_rate: Optional[Decimal] = None
    # Optional fields the caller explicitly sent as null: they are cleared, while
    # an omitted field is left unchanged. Only CLEARABLE_TEMPLATE_FIELDS apply.
    cleared: frozenset[str] = frozenset()


CLEARABLE_TEMPLATE_FIELDS = frozenset({"notes", "terms", "default_vat_rate"})


@dataclass(frozen=True)
class ApplyTemplateInput:
    """Input for ApplyTemplateToCreateDocumentUseCase.

    Everything not listed here is copied from the template's stored content.
    """

    template_id: UUID
    user_id: UUID
    recipient_name: str
    company_id: Optional[UUID] = None
    project_id: Optional[UUID] = None
    recipient_address: Optional[str] = None
    recipient_email: Optional[str] = None
    recipient_siret: Optional[str] = None
    issue_date: Optional[date] = None  # defaults to today


# ---------------------------------------------------------------------------
# Response DTOs
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ItemResponse:
    """Serialisable line item with computed totals."""

    description: str
    quantity: Decimal
    unit_price: Decimal
    vat_rate: Decimal
    total_ht: Decimal
    total_tva: Decimal
    total_ttc: Decimal
    category: Optional[str] = None


@dataclass(frozen=True)
class BillingDocumentResponse:
    """Serialisable billing document with computed totals."""

    id: UUID
    user_id: UUID
    kind: str
    document_number: str
    status: str
    issue_date: date
    created_at: datetime
    updated_at: datetime
    recipient_name: str
    issuer_legal_name: str
    issuer_address: str
    items: list[ItemResponse]
    total_ht: Decimal
    total_tva: Decimal
    total_ttc: Decimal
    company_id: Optional[UUID] = None
    project_id: Optional[UUID] = None
    validity_until: Optional[date] = None
    payment_due_date: Optional[date] = None
    payment_terms: Optional[str] = None
    recipient_address: Optional[str] = None
    recipient_email: Optional[str] = None
    recipient_siret: Optional[str] = None
    notes: Optional[str] = None
    terms: Optional[str] = None
    signature_block_text: Optional[str] = None
    issuer_siret: Optional[str] = None
    issuer_tva_number: Optional[str] = None
    issuer_iban: Optional[str] = None
    issuer_bic: Optional[str] = None
    issuer_logo_url: Optional[str] = None
    source_devis_id: Optional[UUID] = None
    # Mirror of source_devis_id seen from the devis: the facture that was created
    # from it. None on a facture and on a devis nobody converted yet, which is what
    # tells a client the conversion is still on offer.
    converted_to_facture_id: Optional[UUID] = None
    # Status of that facture: the devis stays locked (no edit, no status change)
    # until it is "cancelled". None whenever converted_to_facture_id is None.
    converted_facture_status: Optional[str] = None
    # S3-BE-3 (read only): the legal lines and the "Objet" this document copied when it was
    # created. Both None on a document created before S3-BE-3 (it prints as before).
    issuer_legal_mentions: Optional[dict] = None
    objet_text: Optional[str] = None

    @staticmethod
    def from_entity(
        doc: BillingDocument,
        converted_to_facture_id: Optional[UUID] = None,
        converted_facture_status: Optional[str] = None,
    ) -> "BillingDocumentResponse":
        """Build response DTO from a domain entity.

        The conversion link is not carried by the entity — the caller resolves it
        and passes it in.
        """
        item_responses = [
            ItemResponse(
                description=it.description,
                quantity=it.quantity,
                unit_price=it.unit_price,
                vat_rate=it.vat_rate,
                total_ht=it.total_ht,
                total_tva=it.total_tva,
                total_ttc=it.total_ttc,
                category=it.category,
            )
            for it in doc.items
        ]
        return BillingDocumentResponse(
            id=doc.id,
            user_id=doc.user_id,
            company_id=doc.company_id,
            kind=doc.kind.value,
            document_number=doc.document_number,
            status=doc.status.value,
            issue_date=doc.issue_date,
            created_at=doc.created_at,
            updated_at=doc.updated_at,
            recipient_name=doc.recipient_name,
            issuer_legal_name=doc.issuer_legal_name,
            issuer_address=doc.issuer_address,
            items=item_responses,
            total_ht=doc.total_ht,
            total_tva=doc.total_tva,
            total_ttc=doc.total_ttc,
            project_id=doc.project_id,
            validity_until=doc.validity_until,
            payment_due_date=doc.payment_due_date,
            payment_terms=doc.payment_terms,
            recipient_address=doc.recipient_address,
            recipient_email=doc.recipient_email,
            recipient_siret=doc.recipient_siret,
            notes=doc.notes,
            terms=doc.terms,
            signature_block_text=doc.signature_block_text,
            issuer_siret=doc.issuer_siret,
            issuer_tva_number=doc.issuer_tva_number,
            issuer_iban=doc.issuer_iban,
            issuer_bic=doc.issuer_bic,
            issuer_logo_url=doc.issuer_logo_url,
            source_devis_id=doc.source_devis_id,
            converted_to_facture_id=converted_to_facture_id,
            converted_facture_status=converted_facture_status,
            issuer_legal_mentions=(dict(doc.issuer_legal_mentions) if doc.issuer_legal_mentions is not None else None),
            objet_text=doc.objet_text,
        )


@dataclass(frozen=True)
class BillingTemplateResponse:
    """Serialisable billing template."""

    id: UUID
    user_id: UUID
    kind: str
    name: str
    created_at: datetime
    updated_at: datetime
    items: list[ItemResponse]
    notes: Optional[str] = None
    terms: Optional[str] = None
    default_vat_rate: Optional[Decimal] = None
    company_id: Optional[UUID] = None

    @staticmethod
    def from_entity(tpl: BillingDocumentTemplate) -> "BillingTemplateResponse":
        """Build response DTO from a domain entity."""
        item_responses = [
            ItemResponse(
                description=it.description,
                quantity=it.quantity,
                unit_price=it.unit_price,
                vat_rate=it.vat_rate,
                total_ht=it.total_ht,
                total_tva=it.total_tva,
                total_ttc=it.total_ttc,
                category=it.category,
            )
            for it in tpl.items
        ]
        return BillingTemplateResponse(
            id=tpl.id,
            user_id=tpl.user_id,
            kind=tpl.kind.value,
            name=tpl.name,
            created_at=tpl.created_at,
            updated_at=tpl.updated_at,
            items=item_responses,
            notes=tpl.notes,
            terms=tpl.terms,
            default_vat_rate=tpl.default_vat_rate,
            company_id=tpl.company_id,
        )


# ---------------------------------------------------------------------------
# Project-scoped billing document summary DTO (read-only, project:read gated)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProjectBillingDocumentSummary:
    """Lightweight billing document summary for the project billing-documents list.

    Returned by ListProjectBillingDocumentsUseCase — access gated by project:read,
    NOT billing ownership.
    """

    id: UUID
    kind: str  # "devis" | "facture"
    document_number: str
    status: str
    issue_date: date
    recipient_name: str
    total_ht: float
    total_ttc: float
    # S3-BE-11 wave 2: the facture's due date (block 2 "hạn 01/01/2027"); None for a devis
    # or a facture without one.
    payment_due_date: Optional[date] = None
    # Whole days past that date of an unpaid facture on the business day (rule B12, the
    # company overview's ``client_owed.overdue``); None when not overdue or without a day.
    overdue_days: Optional[int] = None

    @staticmethod
    def from_entity(doc: BillingDocument, today: Optional[date] = None) -> "ProjectBillingDocumentSummary":
        """Build summary DTO from a domain entity; ``today`` (business day) gives ``overdue_days``."""
        return ProjectBillingDocumentSummary(
            id=doc.id,
            kind=doc.kind.value,
            document_number=doc.document_number,
            status=doc.status.value,
            issue_date=doc.issue_date,
            recipient_name=doc.recipient_name,
            total_ht=float(doc.total_ht),
            total_ttc=float(doc.total_ttc),
            payment_due_date=doc.payment_due_date,
            overdue_days=(
                _overdue_days(doc.kind, doc.status, doc.payment_due_date, today) if today is not None else None
            ),
        )


@dataclass
class ProjectBillingDocumentList:
    """The project billing-documents answer (S3-BE-11 wave 2).

    ``shows_receivables`` is True for an administrator of the project's company (or platform
    ops), the only callers the "Khách hàng & hóa đơn" block is for (po §4 "Who"); then
    ``not_yet_invoiced`` is Q3 with its two parts, or None without an accepted devis.
    """

    documents: list[ProjectBillingDocumentSummary]
    shows_receivables: bool = False
    not_yet_invoiced: Optional[NotYetInvoiced] = None
    # Design gate C5: the site's documents by step (count, TTC), for the same callers as Q3.
    summary: Optional[dict[str, tuple[Decimal, int]]] = None
    # The business day (Europe/Paris) the steps and each item's ``overdue_days`` are read on;
    # set with ``summary`` (WA's block 2 prints it beside "Quá hạn", never the reader's clock).
    as_of: Optional[date] = None


# ---------------------------------------------------------------------------
# Activity suggestions DTOs (phase 04)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ActivityCategoryDTO:
    """A distinct category used by the requester's billing documents."""

    name: str
    frequency: int


@dataclass(frozen=True)
class ActivitySuggestionDTO:
    """Aggregated suggestion for a (category, description) pair."""

    description: str
    frequency: int
    category: Optional[str] = None
    last_unit: Optional[str] = None
    last_unit_price: Optional[str] = None  # Decimal as string for precision
    last_vat_rate: Optional[str] = None  # Decimal as string for precision


@dataclass(frozen=True)
class ActivitySuggestionsResponse:
    """Response DTO for ListActivitySuggestionsUseCase."""

    categories: list[ActivityCategoryDTO]
    suggestions: list[ActivitySuggestionDTO]
