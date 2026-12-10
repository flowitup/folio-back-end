"""The company's expenses paid with personal money, grouped by site (sprint 5, owner card A).

GET /companies/<company_id>/personal-expenses
    → 200 {"company_id", "total", "count", "sites": [{"id", "name", "total", "count",
           "expenses": [{"id", "invoice_number", "type", "issue_date", "recipient_name",
                         "payment_method_label", "refundable_status", "refunded_by",
                         "amount"}, ...]}, ...]}
    → 403 the caller is not an administrator of this company (manager, member, other company)
    → 404 unknown company

Read only: the list the tile "Chi bằng tiền cá nhân" of the company page opens. The rows are
the ones a site's personal total adds up (paid with a method flagged personal, not reimbursed
by the company); ``total`` is the tile's own figure (``totals.personal_spent.total`` of
``GET /companies/<id>/overview``). Amounts are strings with two decimals; a credit note is a
row with a negative amount. Sites by name, rows newest first; a site without such an expense
is absent. Same right as the overview: the company's administrators.
"""

from __future__ import annotations

from typing import List, Optional
from uuid import UUID

from flask import jsonify
from flask_jwt_extended import jwt_required
from pydantic import BaseModel

from app.api.openapi import openapi_doc
from app.api.v1.companies import companies_bp
from app.api.v1.companies.decorators import require_company_role
from app.api.v1.companies.overview_routes import _json
from wiring import get_container


class PersonalExpenseRow(BaseModel):
    id: str
    invoice_number: Optional[str]
    type: str
    issue_date: str
    recipient_name: Optional[str]
    payment_method_label: Optional[str]
    refundable_status: Optional[str]
    refunded_by: Optional[str]
    amount: str


class PersonalExpensesSite(BaseModel):
    id: str
    name: str
    total: str
    count: int
    expenses: List[PersonalExpenseRow]


class CompanyPersonalExpensesResponse(BaseModel):
    company_id: str
    total: str
    count: int
    sites: List[PersonalExpensesSite]


@companies_bp.route("/companies/<company_id>/personal-expenses", methods=["GET"])
@openapi_doc(
    summary="Company expenses paid with personal money, grouped by site (company admin)",
    responses={200: CompanyPersonalExpensesResponse},
    tags=["companies"],
)
@jwt_required()
@require_company_role("admin")
def get_company_personal_expenses(company_id: str):
    answer = get_container().list_company_personal_expenses_usecase.execute(UUID(company_id))
    sites = [{**site, "expenses": [{**row, "id": str(row["id"])} for row in site["expenses"]]} for site in answer.sites]
    body = CompanyPersonalExpensesResponse.model_validate(
        {
            "company_id": str(answer.company_id),
            "total": _json(answer.total),
            "count": answer.count,
            "sites": _json(sites),
        }
    )
    return jsonify(body.model_dump())
