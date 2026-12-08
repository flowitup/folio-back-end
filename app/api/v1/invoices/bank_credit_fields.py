"""Bank credit, rule A (S3-BE-6): the list meta block and the tick's user names.

"Chưa giải ngân" = project.budget − ``bank_credit_drawn_total``. The figure and the bar
come from the server; clients never rebuild the rule (owner card option A, 2026-12-08).
The block is shaped so a later flag on manual releases adds fields and changes none.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional
from uuid import UUID

from app.application.invoice.dtos import money
from app.domain.invoice.bank_credit import BankCreditSums

BANK_CREDIT_META_FIELDS = (
    "drawn",
    "manual",
    "bank_refund",
    "client_payments",
    "client_payments_refunded",
    # S3-BE-11: the client payments the bank has not refunded (client_payments minus
    # client_payments_refunded), so the web reads it instead of subtracting.
    "client_payments_unrefunded",
    # S3-BE-10, the flag "Không phải tiền NH": manual rows deducted / not deducted.
    "manual_drawn",
    "manual_not_bank",
)


def bank_credit_meta(sums: Optional[BankCreditSums]) -> dict[str, float | int]:
    """The ``bank_credit_*`` list meta: totals on the cent, counts as ints; zeros when None.

    None is for a caller who does not see the budget: like the release totals, they get
    zeros, never a narrowed figure.
    """
    sums = sums or BankCreditSums()
    out: dict[str, float | int] = {}
    for name in BANK_CREDIT_META_FIELDS:
        out[f"bank_credit_{name}_total"] = money(getattr(sums, f"{name}_total"))
        out[f"bank_credit_{name}_count"] = getattr(sums, f"{name}_count")
    return out


def user_names(user_ids: Iterable[UUID]) -> dict[UUID, str]:
    """Names for the tick caption, one query: display name, else phone, else e-mail.

    The same rule as the month-closure captions of #244 (who closed the month).
    """
    from app import db
    from app.infrastructure.database.models import UserModel

    ids = {uid for uid in user_ids if uid is not None}
    if not ids:
        return {}
    rows = (
        db.session.query(UserModel.id, UserModel.display_name, UserModel.phone, UserModel.email)
        .filter(UserModel.id.in_(list(ids)))
        .all()
    )
    out: dict[UUID, str] = {}
    for uid, display_name, phone, email in rows:
        label = (display_name or "").strip() or (phone or "").strip() or (email or "").strip()
        if label:
            out[uid] = label
    return out


_BY_FIELDS = ("bank_refunded_client_by", "not_bank_money_by")


def enrich_bank_refunded_client_by_name(invoice_dicts: list[dict[str, Any]]) -> None:
    """Fill ``bank_refunded_client_by_name`` and ``not_bank_money_by_name`` (S3-BE-10)
    on serialized invoices, one lookup for all."""
    ids = {UUID(d[f]) for d in invoice_dicts for f in _BY_FIELDS if d.get(f)}
    names = user_names(ids)
    for d in invoice_dicts:
        for f in _BY_FIELDS:
            by = d.get(f)
            d[f"{f}_name"] = names.get(UUID(by)) if by else None
