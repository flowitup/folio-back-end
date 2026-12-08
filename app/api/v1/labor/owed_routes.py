"""Who is still owed on a project (owner card C4 = A; also the C2 preview).

GET /projects/<project_id>/labor-owed-workers[?month=YYYY-MM][&include_settled=1]
    → 200 {"as_of": "YYYY-MM-DD",
           "workers": [{"worker_id", "name", "is_active", "owed", "overpaid", "unassigned_paid",
                        "months": [{"month": "YYYY-MM", "earned", "paid", "remaining"}, ...]}, ...],
           "total_owed": "0.00"}
    → 400 ValidationError for a malformed month

Amounts are strings with two decimals. Each month stands alone (owner, 2026-10-18): ``owed``
adds the months whose ``remaining`` is above 0, ``overpaid`` the months paid beyond what they
earned, and ``unassigned_paid`` the worker's labor payments with no service month, which settle
no month (whatever ``?month`` says). Workers are sorted by ``owed``, largest first, then by
name; those owed nothing are left out unless ``include_settled=1``, which lists every worker of
the project. ``?month`` limits ``months``, ``owed`` and ``overpaid`` to that service month.

Rights: the same as ``labor-payments-summary`` and ``labor-summary`` (``project:read`` and
project access). A restricted member sees only the line of the worker linked to their own
account, and ``total_owed`` is then theirs alone, so nothing about other workers leaks.
"""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import List, Optional
from uuid import UUID

from flask import jsonify, request
from flask_jwt_extended import jwt_required
from pydantic import BaseModel, Field

from app.api.openapi import openapi_doc
from app.api.v1.labor import labor_bp
from app.api.v1.labor._labor_validation_error_helper import _error_response
from app.api.v1.projects.decorators import require_permission, require_project_access
from app.api.v1.projects.labor_scope import labor_scope_for
from app.application.labor.owed_workers_usecase import GetOwedWorkersRequest, OwedWorker
from wiring import get_container

_CENT = Decimal("0.01")
_TRUE = {"1", "true", "yes"}


def _money(value: Decimal) -> str:
    return str(value.quantize(_CENT, rounding=ROUND_HALF_UP))


class OwedWorkersQuery(BaseModel):
    """Query string, for the OpenAPI document only (the route reads request.args)."""

    month: Optional[str] = Field(None, description="One service month, YYYY-MM (the C2 preview).")
    include_settled: Optional[str] = Field(
        None, description="1, true or yes: also list the workers who are owed nothing."
    )


class OwedMonthResponse(BaseModel):
    month: str
    earned: str
    paid: str
    remaining: str


class OwedWorkerResponse(BaseModel):
    worker_id: str
    name: str
    is_active: bool
    owed: str
    overpaid: str
    unassigned_paid: str
    months: List[OwedMonthResponse]


class OwedWorkersResponse(BaseModel):
    as_of: str
    workers: List[OwedWorkerResponse]
    total_owed: str


def _worker_response(w: OwedWorker) -> OwedWorkerResponse:
    return OwedWorkerResponse(
        worker_id=str(w.worker_id),
        name=w.name,
        is_active=w.is_active,
        owed=_money(w.owed),
        overpaid=_money(w.overpaid),
        unassigned_paid=_money(w.unassigned_paid),
        months=[
            OwedMonthResponse(
                month=m.month, earned=_money(m.earned), paid=_money(m.paid), remaining=_money(m.remaining)
            )
            for m in w.months
        ],
    )


@labor_bp.route("/projects/<project_id>/labor-owed-workers", methods=["GET"])
@openapi_doc(
    summary="Workers still owed on the project, month by month (largest first)",
    query=OwedWorkersQuery,
    responses={200: OwedWorkersResponse},
    tags=["labor"],
)
@jwt_required()
@require_permission("project:read")
@require_project_access(write=False)
def get_labor_owed_workers(project_id: str):
    month_str = request.args.get("month")
    try:
        month = datetime.strptime(month_str, "%Y-%m").date() if month_str else None
    except ValueError:
        return _error_response("ValidationError", f"Invalid month format: {month_str}. Expected YYYY-MM", 400)
    include_settled = (request.args.get("include_settled") or "").strip().lower() in _TRUE

    result = get_container().get_owed_workers_usecase.execute(
        GetOwedWorkersRequest(project_id=UUID(project_id), month=month, include_settled=include_settled)
    )

    scope = labor_scope_for(project_id)
    visible = [w for w in result.workers if scope.allows_worker(w.worker_id)]
    return jsonify(
        OwedWorkersResponse(
            as_of=result.as_of.isoformat(),
            workers=[_worker_response(w) for w in visible],
            # Re-derived from the visible lines: a restricted member's total is their own.
            total_owed=_money(sum((w.owed for w in visible), Decimal("0"))),
        ).model_dump()
    )
