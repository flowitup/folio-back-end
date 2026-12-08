"""The company page in one answer (S3-BE-11, owner card 1 = A, ``po.md`` §17.4 and §17.5).

GET /companies/<company_id>/overview
    → 200 {"company_id", "as_of": "YYYY-MM-DD", "site_count", "failed_sites": [{"id", "name"}],
           "totals": {...} | null, "sites": [{...}, ...]}
    → 403 the caller is not an administrator of this company (manager, member, other company)
    → 404 unknown company
    → 503 {"error": "ServiceUnavailable", "message"} when no site at all could be computed
      (an outage, not a site: the page shows its error state and "Thử lại")

Read only. The figures come from the functions of the site routes (``GET /projects``, the
invoice-list meta, the "Hoàn tiền" list filter, the B12 overdue rule), run once for all the
sites. Amounts are strings with two decimals; a balance below zero is a signed string
("-94906.68"); counts are integers; ``used_pct`` is a number rounded half up to two decimals,
for display only. A site that cannot be computed keeps its name, ``status: "failed"`` and no
figure (never zero); it is listed in ``failed_sites`` and ``totals`` is then ``null``. When
every site fails, the answer is a 503, never a page of failed rows.
The two purses are reported above and below zero, never as a net; the two refund lanes are
never added.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from flask import jsonify
from flask_jwt_extended import jwt_required

from app.api.openapi import openapi_doc
from app.api.v1.companies import companies_bp
from app.api.v1.companies.decorators import require_company_role
from wiring import get_container

_CENT = Decimal("0.01")
_DISPLAY_NUMBERS = frozenset({"used_pct"})


def _json(value: Any, key: str = "") -> Any:
    """Decimals → two-decimal strings (``used_pct`` → number), dates → ISO, recursively."""
    if isinstance(value, Decimal):
        cents = value.quantize(_CENT, rounding=ROUND_HALF_UP)
        return float(cents) if key in _DISPLAY_NUMBERS else str(cents)
    if isinstance(value, dict):
        return {k: _json(v, k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(v) for v in value]
    if isinstance(value, date):
        return value.isoformat()
    return value


@companies_bp.route("/companies/<company_id>/overview", methods=["GET"])
@openapi_doc(
    summary="Company overview: tiles, one row per site and the total row (company admin)",
    tags=["companies"],
)
@jwt_required()
@require_company_role("admin")
def get_company_overview(company_id: str):
    overview = get_container().get_company_overview_usecase.execute(UUID(company_id))
    if overview.sites and len(overview.failed_sites) == len(overview.sites):
        return (
            jsonify({"error": "ServiceUnavailable", "message": "The company's figures cannot be computed now."}),
            503,
        )
    return jsonify(
        {
            "company_id": str(overview.company_id),
            "as_of": overview.as_of.isoformat(),
            "site_count": len(overview.sites),
            "failed_sites": overview.failed_sites,
            "totals": _json(overview.totals) if overview.totals is not None else None,
            "sites": _json(overview.sites),
        }
    )
