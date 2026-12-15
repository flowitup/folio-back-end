"""Weekly labor plan API routes (planned vs actual per day).

GET    /projects/<project_id>/labor-week-plan?from=YYYY-MM-DD&to=YYYY-MM-DD
POST   /projects/<project_id>/labor-week-plan
PATCH  /projects/<project_id>/labor-week-plan/<item_id>
DELETE /projects/<project_id>/labor-week-plan/<item_id>

Read needs project:read; writes need project:manage_labor (members only read).
"""

from datetime import date, datetime
from typing import List, Literal, Optional
from uuid import UUID

from flask import jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from pydantic import BaseModel, Field, ValidationError

from app.api.openapi import openapi_doc
from app.api.v1.labor import labor_bp
from app.api.v1.labor._labor_validation_error_helper import (
    _error_response,
    validation_error_response as _validation_error_response,
)
from app.api.v1.projects.decorators import require_permission
from app.application.labor.labor_week_plan_usecases import LaborWeekPlanNotFound
from app.domain.entities.labor_week_plan_item import LaborWeekPlanItem
from app.infrastructure.rate_limiter import limiter
from wiring import get_container

Status = Literal["planned", "done", "partial", "skipped"]
Reason = Literal["materials", "weather", "labor", "drawings", "client", "other"]
DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"


class CreateItemSchema(BaseModel):
    date: str = Field(..., pattern=DATE_PATTERN)
    planned: str = Field("", max_length=500)
    actual: Optional[str] = Field(None, max_length=1000)
    status: Status = "planned"
    reason_code: Optional[Reason] = None
    reason_note: Optional[str] = Field(None, max_length=1000)
    worker_ids: List[str] = Field(default_factory=list, max_length=50)
    unplanned: bool = False
    carried_from: Optional[str] = None


class UpdateItemSchema(BaseModel):
    date: Optional[str] = Field(None, pattern=DATE_PATTERN)
    planned: Optional[str] = Field(None, max_length=500)
    actual: Optional[str] = Field(None, max_length=1000)
    status: Optional[Status] = None
    reason_code: Optional[Reason] = None
    reason_note: Optional[str] = Field(None, max_length=1000)
    worker_ids: Optional[List[str]] = Field(None, max_length=50)
    position: Optional[int] = Field(None, ge=0, le=1000)


def _day(text: str) -> date:
    return datetime.strptime(text, "%Y-%m-%d").date()


def _out(i: LaborWeekPlanItem) -> dict:
    return {
        "id": str(i.id),
        "project_id": str(i.project_id),
        "date": i.date.isoformat(),
        "position": i.position,
        "planned": i.planned,
        "actual": i.actual,
        "status": i.status,
        "reason_code": i.reason_code,
        "reason_note": i.reason_note,
        "worker_ids": list(i.worker_ids),
        "unplanned": i.unplanned,
        "carried_from": str(i.carried_from) if i.carried_from else None,
        "updated_at": i.updated_at.isoformat() if i.updated_at else "",
    }


@labor_bp.route("/projects/<project_id>/labor-week-plan", methods=["GET"])
@openapi_doc(summary="List the weekly labor plan items of a project", tags=["labor"])
@jwt_required()
@require_permission("project:read")
def list_labor_week_plan(project_id: str):
    try:
        pid = UUID(project_id)
        date_from = _day(request.args.get("from", ""))
        date_to = _day(request.args.get("to", ""))
        items = get_container().labor_week_plan_usecases.list(pid, date_from, date_to)
    except ValueError as e:
        return _error_response("ValidationError", str(e), 400)
    return jsonify({"items": [_out(i) for i in items]})


@labor_bp.route("/projects/<project_id>/labor-week-plan", methods=["POST"])
@openapi_doc(summary="Add an item to the weekly labor plan", request=CreateItemSchema, tags=["labor"])
@jwt_required()
@limiter.limit("120 per minute")
@require_permission("project:manage_labor")
def create_labor_week_plan_item(project_id: str):
    try:
        data = CreateItemSchema.model_validate(request.get_json() or {})
    except ValidationError as e:
        return _validation_error_response(e)
    try:
        user_id = get_jwt_identity()
        item = get_container().labor_week_plan_usecases.create(
            UUID(project_id),
            _day(data.date),
            data.planned,
            created_by=UUID(user_id) if user_id else None,
            actual=data.actual,
            status=data.status,
            reason_code=data.reason_code,
            reason_note=data.reason_note,
            worker_ids=data.worker_ids,
            unplanned=data.unplanned,
            carried_from=UUID(data.carried_from) if data.carried_from else None,
        )
    except ValueError as e:
        return _error_response("ValidationError", str(e), 400)
    return jsonify(_out(item)), 201


@labor_bp.route("/projects/<project_id>/labor-week-plan/<item_id>", methods=["PATCH"])
@openapi_doc(summary="Update a weekly labor plan item", request=UpdateItemSchema, tags=["labor"])
@jwt_required()
@limiter.limit("120 per minute")
@require_permission("project:manage_labor")
def update_labor_week_plan_item(project_id: str, item_id: str):
    try:
        data = UpdateItemSchema.model_validate(request.get_json() or {})
    except ValidationError as e:
        return _validation_error_response(e)
    changes = data.model_dump(exclude_unset=True)
    if "date" in changes:
        changes["date"] = _day(changes["date"]) if changes["date"] else None
        if changes["date"] is None:
            del changes["date"]
    try:
        item = get_container().labor_week_plan_usecases.update(UUID(project_id), UUID(item_id), **changes)
    except LaborWeekPlanNotFound:
        return _error_response("NotFound", "Item not found", 404)
    except ValueError as e:
        return _error_response("ValidationError", str(e), 400)
    return jsonify(_out(item))


@labor_bp.route("/projects/<project_id>/labor-week-plan/<item_id>", methods=["DELETE"])
@openapi_doc(summary="Delete a weekly labor plan item", tags=["labor"])
@jwt_required()
@limiter.limit("120 per minute")
@require_permission("project:manage_labor")
def delete_labor_week_plan_item(project_id: str, item_id: str):
    try:
        get_container().labor_week_plan_usecases.delete(UUID(project_id), UUID(item_id))
    except LaborWeekPlanNotFound:
        return _error_response("NotFound", "Item not found", 404)
    except ValueError as e:
        return _error_response("ValidationError", str(e), 400)
    return jsonify({"deleted": True})
