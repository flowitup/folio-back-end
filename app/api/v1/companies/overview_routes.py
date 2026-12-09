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
``totals.labor_unpaid.workers`` lists every person still owed (largest first) with the ids of
his sites, his months still owed and his amount; ``worker_count`` counts them. The amounts are
the site rows' own (worker, month) shortfalls, never set off, so they add up to
``totals.labor_unpaid.total`` to the cent. Withheld with the totals while a site is failed.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, List, Optional
from uuid import UUID

from flask import jsonify
from flask_jwt_extended import jwt_required
from pydantic import BaseModel, Field

from app.api.openapi import openapi_doc
from app.api.v1.companies import companies_bp
from app.api.v1.companies.decorators import require_company_role
from wiring import get_container

_CENT = Decimal("0.01")
_DISPLAY_NUMBERS = frozenset({"used_pct"})


class OverviewCountTotal(BaseModel):
    count: int
    total: str


class OverviewTotalSites(BaseModel):
    total: str
    site_count: int


class OverviewLane(BaseModel):
    total: str
    count: int


class OverviewLaneTotal(BaseModel):
    total: str
    count: int
    site_count: int


class OverviewMonthAmount(BaseModel):
    month: str
    amount: str


class OverviewLaborUnpaid(BaseModel):
    total: str
    by_month: List[OverviewMonthAmount]


class OverviewOwedWorker(BaseModel):
    """One person still owed over the company's sites ("Thợ chờ lương nhiều nhất")."""

    key: str = Field(
        ...,
        description=(
            "What makes his worker rows on several sites one person (PO W7-2): the person's id "
            "(workers.person_id); a row without a person joins the one person of the company with "
            'that name, else the other rows without a person of that name (key "name:" + the '
            "web's personKey: NFC, trimmed, inner spaces made one, lower case); with two or more "
            'persons of that name it stands alone (key "row:" + the row\'s id). Two different '
            "persons are never joined; the three shapes never meet."
        ),
    )
    name: str
    site_ids: List[str] = Field(
        ..., description="The sites where he is still owed, in the order of sites[] (their names are in sites[])."
    )
    months: List[str] = Field(..., description='The months still owed, "YYYY-MM", oldest first.')
    amount: str = Field(
        ...,
        description=(
            "What he is still owed: his shortfalls site by site and month by month, never set off "
            "(as labor_unpaid). The amounts of all the rows add up to labor_unpaid.total."
        ),
    )


class OverviewTotalsLaborUnpaid(OverviewLaborUnpaid):
    worker_count: int = Field(..., description="The number of persons still owed (the length of workers).")
    workers: List[OverviewOwedWorker] = Field(
        ..., description="Every person still owed, largest amount first, then by name; not a top N."
    )


class OverviewSiteBudget(BaseModel):
    total: Optional[str]
    spent: str
    remaining: Optional[str]
    used_pct: Optional[float]


class OverviewOverdue(BaseModel):
    count: int
    total: str
    max_days: Optional[int]


class OverviewSiteClientOwed(BaseModel):
    overdue: OverviewOverdue
    not_due: OverviewCountTotal
    all: OverviewCountTotal


class OverviewRefunds(BaseModel):
    company_owes: OverviewLane
    bank_owes: OverviewLane


class OverviewPurses(BaseModel):
    company: str
    personal: str


class OverviewSiteResponse(BaseModel):
    """One site; ``status`` is "ok" or "failed" (then every figure is null)."""

    id: str
    name: str
    status: str
    budget: Optional[OverviewSiteBudget]
    personal_spent: Optional[str]
    labor_unpaid: Optional[OverviewLaborUnpaid]
    client_owed: Optional[OverviewSiteClientOwed]
    refunds: Optional[OverviewRefunds]
    purses: Optional[OverviewPurses]


class OverviewTotalsBudget(BaseModel):
    total: str
    spent: str
    spent_on_budgeted: str
    remaining: str
    used_pct: Optional[float]
    site_count: int
    budgeted_site_count: int = Field(
        ...,
        description=(
            "The sites with a budget (a site has a budget when its budget is set and above 0), counted in "
            "the same pass as site_count, so 0 <= budgeted_site_count <= site_count. The sites without a "
            "budget are site_count - budgeted_site_count (po.md W3-1c {k}); no third count is served."
        ),
    )


class OverviewTotalsClientOwed(BaseModel):
    overdue: OverviewCountTotal
    not_due: OverviewCountTotal
    all: OverviewCountTotal


class OverviewTotalsRefunds(BaseModel):
    company_owes: OverviewLaneTotal
    bank_owes: OverviewLaneTotal


class OverviewPurseSplit(BaseModel):
    above_zero: OverviewTotalSites
    below_zero: OverviewTotalSites


class OverviewFundBalances(BaseModel):
    company_purse: OverviewPurseSplit
    personal_purse: OverviewPurseSplit


class OverviewDocuments(BaseModel):
    accepted_quotes: OverviewCountTotal
    draft: OverviewCountTotal
    sent_not_due: OverviewCountTotal
    overdue: OverviewCountTotal
    paid: OverviewCountTotal
    cancelled: OverviewCountTotal


class OverviewTotalsResponse(BaseModel):
    site_count: int
    budget: OverviewTotalsBudget
    personal_spent: OverviewTotalSites
    labor_unpaid: OverviewTotalsLaborUnpaid
    client_owed: OverviewTotalsClientOwed
    refunds: OverviewTotalsRefunds
    fund_balances: OverviewFundBalances
    documents: OverviewDocuments


class OverviewFailedSite(BaseModel):
    id: str
    name: str


class CompanyOverviewResponse(BaseModel):
    """``totals`` is null while a site is failed."""

    company_id: str
    as_of: str
    site_count: int
    failed_sites: List[OverviewFailedSite]
    totals: Optional[OverviewTotalsResponse]
    sites: List[OverviewSiteResponse]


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
    responses={200: CompanyOverviewResponse},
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
    body = CompanyOverviewResponse.model_validate(
        {
            "company_id": str(overview.company_id),
            "as_of": overview.as_of.isoformat(),
            "site_count": len(overview.sites),
            "failed_sites": overview.failed_sites,
            "totals": _json(overview.totals) if overview.totals is not None else None,
            "sites": _json(overview.sites),
        }
    )
    return jsonify(body.model_dump())
