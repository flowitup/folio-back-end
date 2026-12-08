"""Invoice export formatting helpers — re-export labor helpers + invoice-specific bits.

Reuses format_eur_fr and slugify_project_name from app.domain.labor.export.format verbatim
(proven, fr-FR locked). Invoice-specific helpers (e.g. format_invoice_number) live here
when needed in future.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, localcontext

from app.domain.entities.invoice import InvoiceType
from app.domain.invoice.export.labels import DEFAULT_LOCALE, t, type_label, type_labels
from app.domain.labor.export.format import format_eur_fr, format_generated_at, slugify_project_name  # noqa: F401
from app.domain.labor.export.labels import month_label  # noqa: F401

TYPE_LABEL_EN = type_labels("en")

# The line of the release created for a bank refund is stored in French
# (app/infrastructure/adapters/funds_release_adapter.py); it is translated where it is shown.
BANK_REFUND_LINE_PREFIX = "Remboursement banque — "


def round_cents(value: Decimal) -> Decimal:
    """A money amount rounded half-up to the cent, as the API serialises it (dtos.money)."""
    if not value.is_finite():
        return value
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, value.adjusted() + 3)
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _flagged_type_label(invoice_type: InvoiceType, is_cash_advance: bool, locale: str) -> str:
    label = type_label(invoice_type.value, locale)
    return f"{label} ({t(locale, 'cash_advance')})" if is_cash_advance else label


def invoice_type_label(inv, locale: str = DEFAULT_LOCALE) -> str:
    """Row label for an exported invoice: its ledger type, flagged when it is a cash advance.

    A cash advance is listed under Others (see Invoice.ledger_type); the suffix keeps it
    distinguishable from a real Others expense for whoever reads the export.
    """
    return _flagged_type_label(inv.ledger_type, inv.is_cash_advance, locale)


def subtotal_type_label(sub, locale: str = DEFAULT_LOCALE) -> str:
    """Label of a subtotal row, flagged the same way when it sums cash advances.

    Funding rows (released funds, cash advances) say they are left out of the
    expenses total, so the expense rows visibly add up to it.
    """
    label = _flagged_type_label(sub.type, sub.is_cash_advance, locale)
    return t(locale, "not_in_total", label=label) if is_funding_subtotal(sub) else label


def is_funding(inv) -> bool:
    """Money released to the project, or a cash advance: listed apart, outside the expenses total."""
    return inv.type == InvoiceType.RELEASED_FUNDS


def is_funding_subtotal(sub) -> bool:
    """A subtotal row of funding (released funds or cash advances)."""
    return sub.type == InvoiceType.RELEASED_FUNDS or sub.is_cash_advance


def invoice_item_label(inv, description: str, locale: str = DEFAULT_LOCALE) -> str:
    """An item's description in `locale`: the auto bank-refund line is translated, the rest is as typed."""
    if (
        inv.type == InvoiceType.RELEASED_FUNDS
        and inv.is_auto_generated
        and description.startswith(BANK_REFUND_LINE_PREFIX)
    ):
        return t(locale, "bank_refund_line", number=description[len(BANK_REFUND_LINE_PREFIX) :])
    return description


# ---------------------------------------------------------------------------
# S3-BE-7 (B9): the four last columns of an expense row — HT, TVA, purse, refund state
# ---------------------------------------------------------------------------

PURSE_COMPANY = "company"
PURSE_PERSONAL = "personal"
PURSE_NONE = "none"


def vat_split(inv) -> tuple[Decimal, Decimal]:
    """(HT, TVA) of a row, as the app splits it (web ``invoiceTotals``, the print page).

    HT is the sum of the lines' HT, each rounded half-up to the cent like the line TTCs
    the total is made of; TVA is the TTC minus HT, so HT + TVA is the Total column.
    """
    total_ht = sum((round_cents(item.total_ht) for item in inv.items), Decimal("0"))
    return total_ht, round_cents(inv.total_amount) - total_ht


def has_vat(inv) -> bool:
    """A row "with VAT": at least one line with a rate above 0 (the print page's test)."""
    return any(item.vat_rate > 0 for item in inv.items)


def export_vat_split(inv):
    """The "Chưa thuế (HT)" and "Thuế (TVA)" cells of a row: (HT, TVA), or (None, None).

    Only a row with VAT is split (PO note 1, wave 6): a row without a rate and a funding
    row leave both cells empty, since Folio does not know what the paper carried, and no
    rate is ever applied to a total.
    """
    if is_funding(inv) or not has_vat(inv):
        return None, None
    return vat_split(inv)


def _company_reimbursed(inv) -> bool:
    """The company paid a personally funded expense back, alone or with the bank."""
    return inv.refundable_status == "refunded" and inv.refunded_by != "bank"


def invoice_purse(inv, company_method_ids, personal_method_ids):
    """The purse a row counts in, by the Chi phí list's rules (web ``invoicePurse``).

    None for a funds release (money in, not spend); a cash advance is company money.
    Personal: paid with a personal-purse method and not reimbursed by the company.
    Company: paid with a company-purse method, or reimbursed by the company.
    """
    if inv.type == InvoiceType.RELEASED_FUNDS:
        return PURSE_COMPANY if inv.is_cash_advance else None
    method = inv.payment_method_id
    if method is not None and method in personal_method_ids and not _company_reimbursed(inv):
        return PURSE_PERSONAL
    if (method is not None and method in company_method_ids) or _company_reimbursed(inv):
        return PURSE_COMPANY
    return PURSE_NONE


def refund_pending(inv, purse) -> tuple[bool, bool]:
    """(counted in "Chờ công ty hoàn", counted in "Chờ ngân hàng hoàn") for one row.

    The same two figures as the Chi phí strip of the site (po.md §6), never added:
    - company: an expense of the personal purse still owed back by the company — marked
      refundable or requested, or refunded by the bank alone;
    - bank: any tracked expense the bank has not refunded (refunded_by neither "bank"
      nor "both"), whatever its purse; a row the company refunded stays here (B-126).
    Funds releases and returns carry no refund state.
    """
    if inv.type in (InvoiceType.RELEASED_FUNDS, InvoiceType.RETURN) or not inv.refundable_status:
        return False, False
    status, by = inv.refundable_status, inv.refunded_by
    company = purse == PURSE_PERSONAL and (
        status in ("refundable", "refund_pending") or (status == "refunded" and by == "bank")
    )
    bank = by not in ("bank", "both")
    return company, bank


def refund_state_label(inv, purse, locale: str = DEFAULT_LOCALE) -> str:
    """The "Tình trạng hoàn" cell: words only, never an amount (owner line H7).

    "Chờ công ty hoàn", "Chờ ngân hàng hoàn", both when the row is in both figures,
    "Đã hoàn" when it is tracked and neither side still owes it, empty when not tracked.
    """
    if inv.type in (InvoiceType.RELEASED_FUNDS, InvoiceType.RETURN) or not inv.refundable_status:
        return ""
    company, bank = refund_pending(inv, purse)
    words = []
    if company:
        words.append(t(locale, "refund_awaiting_company"))
    if bank:
        words.append(t(locale, "refund_awaiting_bank"))
    if words:
        return t(locale, "refund_both_sep").join(words)
    return t(locale, "refund_done") if inv.refundable_status == "refunded" else ""


def purse_label(purse, locale: str = DEFAULT_LOCALE) -> str:
    """The "Quỹ" cell in the Chi phí list's words; empty without a purse (Q13) and for a release."""
    return t(locale, f"purse_{purse}") if purse in (PURSE_COMPANY, PURSE_PERSONAL) else ""
