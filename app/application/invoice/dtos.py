"""Shared response DTOs for the invoice application layer."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Optional

from app.domain.entities.invoice import Invoice


def _isoformat_or_none(value: object) -> Optional[str]:
    """Render a date-like value as an ISO string, or None if unset."""
    return value.isoformat() if value is not None else None


def _utc_isoformat_or_none(value: Optional[datetime]) -> Optional[str]:
    """An aware UTC ISO 8601 string; a naive value (SQLite) is taken as UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def money(value: Decimal) -> float:
    """Quantize a monetary Decimal to cents for serialization.

    Domain totals keep full precision (TTC with per-line VAT can carry
    sub-cent digits); money leaves the API rounded to 2 dp HALF_UP, matching
    how billing documents display their totals.

    The precision is widened to the value's size: at the default 28 digits,
    quantize() raises on a larger amount, which made a single oversized expense
    fail every read of its project's ledger.
    """
    if not value.is_finite():
        return float(value)
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, value.adjusted() + 3)
        return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


@dataclass
class InvoiceItemResponse:
    description: str
    quantity: float
    unit_price: float
    total: float
    vat_rate: float = 0.0


@dataclass
class InvoiceResponse:
    id: str
    project_id: str
    invoice_number: str
    type: str
    issue_date: str
    recipient_name: str
    recipient_address: Optional[str]
    notes: Optional[str]
    items: list  # list[InvoiceItemResponse]
    total_amount: float
    created_by: str
    created_at: str
    updated_at: str
    payment_method_id: Optional[str] = None
    payment_method_label: Optional[str] = None
    source_billing_document_id: Optional[str] = None
    is_auto_generated: bool = False
    refundable_status: Optional[str] = None
    # Who issued the refund ('company' | 'bank') — only meaningful when
    # refundable_status == 'refunded'; NULL otherwise.
    refunded_by: Optional[str] = None
    # Supplier-refund link — present only on refund invoices.
    # refunds_invoice_number is enriched at the route layer from a secondary lookup.
    refunds_invoice_id: Optional[str] = None
    refunds_invoice_number: Optional[str] = None
    # Payment month for labor invoices — "YYYY-MM-01" or null. Only settable
    # when the invoice type is 'labor'; always first-of-month.
    service_month: Optional[str] = None
    # How this return is settled ('cash' | 'avoir') — only meaningful on return invoices.
    settled_via: Optional[str] = None
    # Avoir-only link: the invoice this return's credit is applied to.
    # applied_to_invoice_number is enriched at the route layer from a secondary lookup.
    applied_to_invoice_id: Optional[str] = None
    applied_to_invoice_number: Optional[str] = None
    # Worker link for labor invoices — present only when a worker is recorded.
    worker_id: Optional[str] = None
    # Company cash advance flag — released_funds rows only (see Invoice.is_cash_advance).
    is_cash_advance: bool = False
    # Optional row-highlight color — one of the fixed palette, or null (no highlight).
    highlight_color: Optional[str] = None
    # Bank credit, rule A (owner card option A, 2026-12-08). bank_credit_kind is
    # 'manual' | 'bank_refund' | 'client_payment' on releases that are not cash
    # advances, else None; bank_credit_drawn says whether the row lowers
    # "Chưa giải ngân" (one bar segment per drawn row). Clients never rebuild the rule.
    bank_credit_kind: Optional[str] = None
    bank_credit_drawn: bool = False
    # Tick "Ngân hàng đã hoàn cho khách" (client payments only): ISO 8601 UTC time,
    # user id, and that user's name (enriched by the route; None here).
    bank_refunded_client_at: Optional[str] = None
    bank_refunded_client_by: Optional[str] = None
    bank_refunded_client_by_name: Optional[str] = None
    # Flag "Không phải tiền NH" on a manual "Giải ngân" row (S3-BE-10): the boolean, then
    # ISO 8601 UTC time, user id, and that user's name (enriched by the route; None here).
    # A flagged row answers bank_credit_drawn False; bank_credit_kind stays 'manual'.
    not_bank_money: bool = False
    not_bank_money_at: Optional[str] = None
    not_bank_money_by: Optional[str] = None
    not_bank_money_by_name: Optional[str] = None

    @classmethod
    def from_entity(cls, inv: Invoice) -> "InvoiceResponse":
        return cls(
            id=str(inv.id),
            project_id=str(inv.project_id),
            invoice_number=inv.invoice_number,
            type=inv.type.value,
            issue_date=inv.issue_date.isoformat(),
            recipient_name=inv.recipient_name,
            recipient_address=inv.recipient_address,
            notes=inv.notes,
            items=[
                InvoiceItemResponse(
                    description=item.description,
                    quantity=float(item.quantity),
                    unit_price=float(item.unit_price),
                    total=money(item.total),
                    vat_rate=float(item.vat_rate),
                )
                for item in inv.items
            ],
            total_amount=money(inv.total_amount),
            created_by=str(inv.created_by),
            created_at=inv.created_at.isoformat(),
            updated_at=inv.updated_at.isoformat(),
            payment_method_id=str(inv.payment_method_id) if inv.payment_method_id is not None else None,
            payment_method_label=inv.payment_method_label,
            source_billing_document_id=(
                str(inv.source_billing_document_id) if inv.source_billing_document_id is not None else None
            ),
            is_auto_generated=inv.is_auto_generated,
            refundable_status=inv.refundable_status,
            refunded_by=inv.refunded_by,
            refunds_invoice_id=str(inv.refunds_invoice_id) if inv.refunds_invoice_id is not None else None,
            # refunds_invoice_number is None here; the route enriches it via a lookup.
            refunds_invoice_number=None,
            service_month=_isoformat_or_none(inv.service_month),
            settled_via=inv.settled_via,
            applied_to_invoice_id=(str(inv.applied_to_invoice_id) if inv.applied_to_invoice_id is not None else None),
            # applied_to_invoice_number is None here; the route enriches it via a lookup.
            applied_to_invoice_number=None,
            worker_id=str(inv.worker_id) if inv.worker_id is not None else None,
            is_cash_advance=inv.is_cash_advance,
            highlight_color=inv.highlight_color,
            bank_credit_kind=inv.bank_credit_kind.value if inv.bank_credit_kind is not None else None,
            bank_credit_drawn=inv.counts_against_bank_credit,
            bank_refunded_client_at=_utc_isoformat_or_none(inv.bank_refunded_client_at),
            bank_refunded_client_by=(
                str(inv.bank_refunded_client_by) if inv.bank_refunded_client_by is not None else None
            ),
            not_bank_money=inv.is_not_bank_money,
            not_bank_money_at=_utc_isoformat_or_none(inv.not_bank_money_at) if inv.is_not_bank_money else None,
            not_bank_money_by=(
                str(inv.not_bank_money_by) if inv.is_not_bank_money and inv.not_bank_money_by is not None else None
            ),
        )
