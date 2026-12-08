"""Bank credit rule A (owner card option A, 2026-12-08): the row kinds and the sums.

"Chưa giải ngân" = credit − manual releases − bank-refund releases − client payments ticked
"Ngân hàng đã hoàn cho khách". Cash advances are not releases; other types are ignored.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

from app.domain.entities.invoice import BankCreditKind, Invoice, InvoiceType
from app.domain.invoice.bank_credit import BankCreditSums, sum_bank_credit
from app.domain.value_objects.invoice_item import InvoiceItem

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def _row(kind: InvoiceType, amount: str, **extra) -> Invoice:
    return Invoice(
        id=uuid4(),
        project_id=uuid4(),
        invoice_number="FR-1",
        type=kind,
        issue_date=date(2026, 10, 1),
        recipient_name="Ngân hàng",
        created_by=uuid4(),
        created_at=NOW,
        updated_at=NOW,
        items=[InvoiceItem(description="x", quantity=Decimal("1"), unit_price=Decimal(amount))],
        **extra,
    )


def test_kinds_and_what_counts():
    manual = _row(InvoiceType.RELEASED_FUNDS, "1500")
    refund = _row(InvoiceType.RELEASED_FUNDS, "1000", refunds_invoice_id=uuid4(), is_auto_generated=True)
    client = _row(InvoiceType.RELEASED_FUNDS, "20000", source_billing_document_id=uuid4(), is_auto_generated=True)
    ticked = _row(
        InvoiceType.RELEASED_FUNDS,
        "5000",
        source_billing_document_id=uuid4(),
        is_auto_generated=True,
        bank_refunded_client_at=NOW,
        bank_refunded_client_by=uuid4(),
    )
    advance = _row(InvoiceType.RELEASED_FUNDS, "500", is_cash_advance=True)
    expense = _row(InvoiceType.MATERIALS_SERVICES, "300")
    orphan = _row(InvoiceType.RELEASED_FUNDS, "700", is_auto_generated=True)  # its facture was deleted

    assert manual.bank_credit_kind == BankCreditKind.MANUAL and manual.counts_against_bank_credit
    assert refund.bank_credit_kind == BankCreditKind.BANK_REFUND and refund.counts_against_bank_credit
    assert client.bank_credit_kind == BankCreditKind.CLIENT_PAYMENT and not client.counts_against_bank_credit
    assert ticked.counts_against_bank_credit
    assert advance.bank_credit_kind is None and not advance.counts_against_bank_credit
    assert expense.bank_credit_kind is None and not expense.counts_against_bank_credit
    assert orphan.bank_credit_kind == BankCreditKind.MANUAL and orphan.counts_against_bank_credit

    sums = sum_bank_credit([manual, refund, client, ticked, advance, expense, orphan])
    assert sums == BankCreditSums(
        drawn_total=Decimal("8200"),
        drawn_count=4,
        manual_total=Decimal("2200"),
        manual_count=2,
        bank_refund_total=Decimal("1000"),
        bank_refund_count=1,
        client_payments_total=Decimal("25000"),
        client_payments_count=2,
        client_payments_refunded_total=Decimal("5000"),
        client_payments_refunded_count=1,
    )
    assert sums.drawn_total == sums.manual_total + sums.bank_refund_total + sums.client_payments_refunded_total


def test_the_tick_survives_with_updates():
    """FundsReleaseAdapter.sync_funds_release edits a client payment through with_updates."""
    ticked = _row(
        InvoiceType.RELEASED_FUNDS,
        "5000",
        source_billing_document_id=uuid4(),
        is_auto_generated=True,
        bank_refunded_client_at=NOW,
        bank_refunded_client_by=uuid4(),
    )
    edited = ticked.with_updates(recipient_name="Chị Claire", issue_date=date(2026, 11, 2))
    assert edited.bank_refunded_client_at == NOW
    assert edited.bank_refunded_client_by == ticked.bank_refunded_client_by
    assert edited.counts_against_bank_credit


def test_nothing_is_zero():
    assert sum_bank_credit([]) == BankCreditSums()
