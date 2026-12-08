"""``spent_by_purse_and_type`` in the invoice-list meta (S3-BE-11, wave 2).

The site's spend ("Đã chi") split by the purse it went through and by invoice type, with
counts: the parts of the explainer "Còn lại để chi" ("Đã chi … gồm: Quỹ công ty · 83 khoản
… · Quỹ cá nhân · 4 khoản … · Không thuộc quỹ nào · 6 khoản …") and the purse → type links
of block 3 and of the money-flow diagram, so no client adds invoice rows to draw them.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Optional

from app.application.invoice.dtos import money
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
    out: dict[str, dict] = {}
    for purse in SPEND_PURSES:
        raw = cells.get(purse) or {}
        by_type = {kind: (raw.get("by_type") or {}).get(kind, (zero, 0)) for kind in SPEND_TYPES}
        notes_total, notes_count = raw.get("credit_notes") or (zero, 0)
        raw_total = sum((total for total, _ in by_type.values()), zero)
        out[purse] = {
            "total": money(max(raw_total, zero)),
            "count": sum(count for _, count in by_type.values()),
            "by_type": {kind: {"total": money(total), "count": count} for kind, (total, count) in by_type.items()},
            "credit_notes": {"total": money(notes_total), "count": notes_count},
        }
    return out
