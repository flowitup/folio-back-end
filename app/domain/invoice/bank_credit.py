"""The bank-credit figure "Chưa giải ngân", rule A (owner, card option A, 2026-12-08).

"Chưa giải ngân" = the site's credit (project.budget)
  − manual releases ("Giải ngân" rows typed by a user; cash advances are not releases),
    except those flagged "Không phải tiền NH" (owner card 13:57Z, option A; S3-BE-10)
  − bank-refund releases (the automatic row of an expense refunded by the bank)
  − client payments ticked "Ngân hàng đã hoàn cho khách".

A client payment without the tick is not deducted. The per-row rule lives on the entity
(``Invoice.bank_credit_kind`` and ``Invoice.counts_against_bank_credit``); this module only
adds the rows up, so the API's totals and its per-row ``bank_credit_drawn`` flag can never
disagree. Clients read ``drawn_total`` and never rebuild the rule.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from app.domain.entities.invoice import BankCreditKind, Invoice

_ZERO = Decimal("0")


@dataclass(frozen=True)
class BankCreditSums:
    """Totals (raw Decimals) and row counts of a project's releases, by bank-credit kind.

    Invariants: drawn = manual_drawn + bank_refund + client_payments_refunded,
    manual = manual_drawn + manual_not_bank,
    client_payments = client_payments_refunded + client_payments_unrefunded, and
    manual + bank_refund + client_payments = the project's funds_released_total.
    """

    drawn_total: Decimal = _ZERO
    drawn_count: int = 0
    manual_total: Decimal = _ZERO
    manual_count: int = 0
    bank_refund_total: Decimal = _ZERO
    bank_refund_count: int = 0
    client_payments_total: Decimal = _ZERO
    client_payments_count: int = 0
    client_payments_refunded_total: Decimal = _ZERO
    client_payments_refunded_count: int = 0
    # The complement (S3-BE-11, TL review of WB): client payments the bank has not
    # refunded to the client, so no client subtracts one sum from the other.
    client_payments_unrefunded_total: Decimal = _ZERO
    client_payments_unrefunded_count: int = 0
    manual_drawn_total: Decimal = _ZERO
    manual_drawn_count: int = 0
    manual_not_bank_total: Decimal = _ZERO
    manual_not_bank_count: int = 0


def sum_bank_credit(invoices: Iterable[Invoice]) -> BankCreditSums:
    """Add up the release rows of one project; rows of other types are ignored."""
    totals = {kind: _ZERO for kind in BankCreditKind}
    counts = {kind: 0 for kind in BankCreditKind}
    refunded_total, refunded_count = _ZERO, 0
    drawn_total, drawn_count = _ZERO, 0
    not_bank_total, not_bank_count = _ZERO, 0
    for invoice in invoices:
        kind = invoice.bank_credit_kind
        if kind is None:
            continue
        amount = invoice.total_amount
        totals[kind] += amount
        counts[kind] += 1
        if kind == BankCreditKind.CLIENT_PAYMENT and invoice.bank_refunded_client_at is not None:
            refunded_total += amount
            refunded_count += 1
        if kind == BankCreditKind.MANUAL and invoice.is_not_bank_money:
            not_bank_total += amount
            not_bank_count += 1
        if invoice.counts_against_bank_credit:
            drawn_total += amount
            drawn_count += 1
    return BankCreditSums(
        drawn_total=drawn_total,
        drawn_count=drawn_count,
        manual_total=totals[BankCreditKind.MANUAL],
        manual_count=counts[BankCreditKind.MANUAL],
        bank_refund_total=totals[BankCreditKind.BANK_REFUND],
        bank_refund_count=counts[BankCreditKind.BANK_REFUND],
        client_payments_total=totals[BankCreditKind.CLIENT_PAYMENT],
        client_payments_count=counts[BankCreditKind.CLIENT_PAYMENT],
        client_payments_refunded_total=refunded_total,
        client_payments_refunded_count=refunded_count,
        client_payments_unrefunded_total=totals[BankCreditKind.CLIENT_PAYMENT] - refunded_total,
        client_payments_unrefunded_count=counts[BankCreditKind.CLIENT_PAYMENT] - refunded_count,
        manual_drawn_total=totals[BankCreditKind.MANUAL] - not_bank_total,
        manual_drawn_count=counts[BankCreditKind.MANUAL] - not_bank_count,
        manual_not_bank_total=not_bank_total,
        manual_not_bank_count=not_bank_count,
    )
