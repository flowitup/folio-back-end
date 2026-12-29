"""GET /companies/<company_id>/labor-days?month=YYYY-MM

→ 200 {"company_id", "month", "start", "end", "people": [{"key", "name", "day_count",
       "sites": [{"site_id", "site_name", "day_count", "days": [{"date", "shift",
       "supplement_hours"}]}]}]}
→ 400 the month is not YYYY-MM · 403 not an administrator of the company · 404 unknown company

Read only. Who worked on which site, on which days (validated days; the month defaults to the
current one in Paris). A person with rows on several sites is one entry.
"""

from __future__ import annotations

import re
from uuid import UUID

from flask import jsonify, request
from flask_jwt_extended import jwt_required

from app.api.openapi import openapi_doc
from app.api.v1.companies import companies_bp
from app.api.v1.companies.decorators import require_company_role
from wiring import get_container

_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


@companies_bp.route("/companies/<company_id>/labor-days", methods=["GET"])
@openapi_doc(
    summary="Who worked on which site on which days, for a month (company admin)",
    tags=["companies"],
)
@jwt_required()
@require_company_role("admin")
def get_company_labor_days(company_id: str):
    month = request.args.get("month") or None
    if month is not None and not _MONTH.match(month):
        return jsonify({"error": "ValidationError", "message": "month must be YYYY-MM"}), 400
    return jsonify(get_container().get_company_labor_days_usecase.execute(UUID(company_id), month))
