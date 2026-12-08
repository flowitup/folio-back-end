"""``spent_by_purse_and_type`` in the invoice-list meta (S3-BE-11, wave 2).

The site's spend ("Đã chi") split by the purse it went through and by invoice type, with
counts: the parts of the explainer "Còn lại để chi" ("Đã chi … gồm: Quỹ công ty · 83 khoản
… · Quỹ cá nhân · 4 khoản … · Không thuộc quỹ nào · 6 khoản …") and the purse → type links
of block 3 and of the money-flow diagram, so no client adds invoice rows to draw them.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional

from app.application.invoice.dtos import money
from app.domain.invoice.money_flow import MoneyFlow
from app.infrastructure.database.invoice_spend_rules import SPEND_PURSES, SPEND_TYPES


def spent_by_purse_and_type_meta(cells: Optional[dict[str, dict]]) -> dict[str, dict]:
    """Serialize the repository's ``{purse: {"by_type": …, "credit_notes": …}}``; zeros when None.

    Per purse: ``total`` floored at 0 like ``company_spent_total`` / ``personal_spent_total`` and
    ``spent_unassigned`` (so it equals them); ``count`` = expenses (a credit note is no
    "khoản"); ``by_type`` labor / materials_services / others, net of the credit notes, signed:
    they add up to ``total`` whenever ``total`` is above zero, and may add up to less than
    zero under a ``total`` of 0.00 (clients print ``total``, never add cells);
    ``credit_notes`` = the notes netted in (signed total, count).
    """
    zero = Decimal("0")
    cells = cells or {}
    totals = purse_spend_totals(cells)
    out: dict[str, dict] = {}
    for purse in SPEND_PURSES:
        raw = cells.get(purse) or {}
        by_type = {kind: (raw.get("by_type") or {}).get(kind, (zero, 0)) for kind in SPEND_TYPES}
        notes_total, notes_count = raw.get("credit_notes") or (zero, 0)
        out[purse] = {
            "total": money(totals[purse]),
            "count": sum(count for _, count in by_type.values()),
            "by_type": {kind: {"total": money(total), "count": count} for kind, (total, count) in by_type.items()},
            "credit_notes": {"total": money(notes_total), "count": notes_count},
        }
    return out


def purse_spend_totals(cells: Optional[dict[str, dict]]) -> dict[str, Decimal]:
    """Each purse's ``total`` of ``spent_by_purse_and_type`` as a raw Decimal: its kinds added,
    floored at 0. The meta above and the money flow read it, so both print one figure."""
    zero = Decimal("0")
    cells = cells or {}
    out: dict[str, Decimal] = {}
    for purse in SPEND_PURSES:
        by_type = (cells.get(purse) or {}).get("by_type") or {}
        raw_total = sum((by_type.get(kind, (zero, 0))[0] for kind in SPEND_TYPES), zero)
        out[purse] = max(raw_total, zero)
    return out


def money_flow_meta(flow: Optional[MoneyFlow]) -> Optional[dict[str, Any]]:
    """Serialize the money flow (gate C6): amounts as strings with two decimals, like the
    overview and ``labor-owed-workers`` ("98246.28", signed "-3684.60"); None stays None."""
    if flow is None:
        return None
    return {
        "inflows": [
            {"source": row.source, "purse": row.purse, "total": str(row.total), "count": row.count}
            for row in flow.inflows
        ],
        "in_total": str(flow.in_total),
        "unassigned": str(flow.unassigned),
        "company_below_zero": str(flow.company_below_zero),
        "spent": str(flow.spent),
        "cash_advanced": str(flow.cash_advanced),
        "company_left": str(flow.company_left),
        "personal_left": str(flow.personal_left),
        "purses": {"company": str(flow.company_balance), "personal": str(flow.personal_balance)},
        "balanced": flow.balanced,
    }
