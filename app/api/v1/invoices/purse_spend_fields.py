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
from app.domain.invoice.money_flow import MoneyFlow, cents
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


def spent_by_type_across_purses(cells: Optional[dict[str, dict]]) -> dict[str, tuple[Decimal, int]]:
    """Each type of ``spent_by_purse_and_type`` with its three purse cells added (the diagram's
    right-hand nodes, TL ruling of 00:02Z, wave 4): ``total`` = the three cells as served (each
    to the cent, signed, net of the credit notes), ``count`` = their counts. The three totals
    add up to ``spent`` whenever no purse is floored (a purse whose cells add up to less than
    zero is 0.00 in ``spent``)."""
    zero = Decimal("0")
    cells = cells or {}
    out: dict[str, tuple[Decimal, int]] = {}
    for kind in SPEND_TYPES:
        total, count = zero, 0
        for purse in SPEND_PURSES:
            cell_total, cell_count = ((cells.get(purse) or {}).get("by_type") or {}).get(kind, (zero, 0))
            total += cents(cell_total)
            count += cell_count
        out[kind] = (cents(total), count)
    return out


def credit_notes_across_purses(cells: Optional[dict[str, dict]]) -> tuple[Decimal, int]:
    """The credit notes of the three purses added: the three ``credit_notes`` cells as served
    (same sign). They are inside ``spent_by_type`` already, netted from their type."""
    zero = Decimal("0")
    total, count = zero, 0
    for purse in SPEND_PURSES:
        notes_total, notes_count = ((cells or {}).get(purse) or {}).get("credit_notes") or (zero, 0)
        total += cents(notes_total)
        count += notes_count
    return cents(total), count


def money_flow_meta(flow: Optional[MoneyFlow], cells: Optional[dict[str, dict]] = None) -> Optional[dict[str, Any]]:
    """Serialize the money flow (gate C6): amounts as strings with two decimals, like the
    overview and ``labor-owed-workers`` ("98246.28", signed "-3684.60"); None stays None.
    ``cells``: the repository's spend cells, the source of ``spent_by_type`` and
    ``credit_notes`` (the same cells ``spent_by_purse_and_type`` serializes)."""
    if flow is None:
        return None
    notes_total, notes_count = credit_notes_across_purses(cells)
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
        "purse_in": {"company": str(flow.company_in), "personal": str(flow.personal_in)},
        "spent_by_type": {
            kind: {"total": str(total), "count": count}
            for kind, (total, count) in spent_by_type_across_purses(cells).items()
        },
        "credit_notes": {"total": str(notes_total), "count": notes_count},
        "cash_advanced_count": flow.cash_advanced_count,
        "company_spent_with_cash": str(flow.company_spent_with_cash),
        "as_of": flow.as_of.isoformat() if flow.as_of is not None else None,
    }
