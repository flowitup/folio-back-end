"""DTOs for invoice export: ExportFormat, InvoiceExportRange, InvoiceExportContext, TypeSubtotal, InvoiceBundle."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import List, Literal, Optional
from uuid import UUID

from app.domain.entities.invoice import Invoice, InvoiceType

# Literal type alias — not a class, so no instantiation
ExportFormat = Literal["xlsx", "pdf"]


@dataclass(frozen=True)
class InvoiceExportRange:
    """Contiguous month range for export (both ends inclusive, first day of month)."""

    from_month: date  # first day of from-month  e.g. date(2026, 1, 1)
    to_month: date  # first day of to-month    e.g. date(2026, 3, 1)


@dataclass(frozen=True)
class InvoiceExportContext:
    """Metadata carried through the invoice export pipeline."""

    project_name: str
    project_id: UUID
    range: InvoiceExportRange
    generated_at: datetime
    generated_by_email: str
    # Optional invoice-type scope — None means export all types
    type_filter: Optional[InvoiceType] = field(default=None)
    # Language of the labels: "en" (default), "fr" or "vi".
    locale: str = "en"
    # Payment-method ids of the company purse and of the personal purse, for the "Quỹ"
    # column (S3-BE-7, B9). Empty sets: every expense reads "no purse" unless refunded.
    company_payment_method_ids: frozenset = field(default_factory=frozenset)
    personal_payment_method_ids: frozenset = field(default_factory=frozenset)


@dataclass(frozen=True)
class TypeSubtotal:
    """Aggregated totals for a single invoice type."""

    type: InvoiceType
    invoice_count: int
    total_amount: Decimal
    # The cash advances listed under OTHERS: a row of their own, outside the expenses total.
    is_cash_advance: bool = False


@dataclass(frozen=True)
class InvoiceBundle:
    """The full data set passed to builders."""

    invoices: List[Invoice]  # sorted by (issue_date, type, invoice_number)
    # In the order LABOR, MATERIALS_SERVICES, OTHERS, RETURN (the expenses), then the
    # funding rows RELEASED_FUNDS and OTHERS (cash advance) (skip empty).
    subtotals_by_type: List[TypeSubtotal]
    # Total expenses: every row except released funds (money in); returns net in.
    grand_total: Decimal
    invoice_count: int
    # Funds released to the project (money in), shown apart from the expenses.
    released_total: Decimal = Decimal("0")
