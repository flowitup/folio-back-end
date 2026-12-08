"""Tick or untick "Ngân hàng đã hoàn cho khách" on a client payment (owner card A, 2026-12-08).

A client payment is the automatic release a paid facture creates. Ticked, it counts
against the bank credit ("Chưa giải ngân"); unticked, it does not. The row records when
and by whom it was ticked; there is no separate history.

Rights are checked by the route (``project:manage_invoices`` and ``project:view_budget``):
the same pair that may record a "Giải ngân" today.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from app.application.invoice.dtos import InvoiceResponse
from app.application.invoice.ports import IInvoiceRepository
from app.domain.entities.invoice import BankCreditKind
from app.domain.exceptions.invoice_exceptions import InvoiceNotFoundError, NotAClientPaymentError


class SetBankRefundedClientUseCase:
    """Set or clear the tick. Idempotent: a second tick keeps the first time and user."""

    def __init__(self, invoice_repo: IInvoiceRepository) -> None:
        self._invoice_repo = invoice_repo

    def execute(self, project_id: UUID, invoice_id: UUID, user_id: UUID, refunded: bool) -> InvoiceResponse:
        # Row lock (Postgres) so two taps cannot both stamp a time and a user.
        invoice = self._invoice_repo.find_by_id_for_update(invoice_id)
        if invoice is None or invoice.project_id != project_id:
            raise InvoiceNotFoundError(f"Invoice {invoice_id} not found")
        if invoice.bank_credit_kind != BankCreditKind.CLIENT_PAYMENT:
            raise NotAClientPaymentError(
                "Only a client payment (the automatic release of a paid facture) can be ticked"
            )

        ticked = invoice.bank_refunded_client_at is not None
        if refunded and not ticked:
            invoice = self._invoice_repo.update(
                invoice.with_updates(
                    bank_refunded_client_at=datetime.now(timezone.utc),
                    bank_refunded_client_by=user_id,
                )
            )
        elif not refunded and (ticked or invoice.bank_refunded_client_by is not None):
            invoice = self._invoice_repo.update(
                invoice.with_updates(bank_refunded_client_at=None, bank_refunded_client_by=None)
            )
        return InvoiceResponse.from_entity(invoice)
