"""Weekly labor plan API routes (multi-day tasks, a quantity logged per day).

GET    /projects/<project_id>/labor-week-plan?from=YYYY-MM-DD&to=YYYY-MM-DD
POST   /projects/<project_id>/labor-week-plan
PATCH  /projects/<project_id>/labor-week-plan/<item_id>
DELETE /projects/<project_id>/labor-week-plan/<item_id>
PUT    /projects/<project_id>/labor-week-plan/<item_id>/entries/<day>     log a day / add a day
DELETE /projects/<project_id>/labor-week-plan/<item_id>/entries/<day>     remove a day
POST   /projects/<project_id>/labor-week-plan/<item_id>/shift             push the days from a date one day on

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
from app.domain.entities.labor_week_plan_item import LaborWeekPlanEntry, LaborWeekPlanItem
from app.infrastructure.rate_limiter import limiter
from wiring import get_container

Kind = Literal["site", "owner"]
Status = Literal["unrated", "achieved", "acceptable", "not_achieved", "skipped"]
Reason = Literal["materials", "weather", "labor", "drawings", "client", "other"]
DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"
MAX_QTY = 999_999_999


class CreateItemSchema(BaseModel):
    title: str = Field(..., max_length=500)
    start_date: str = Field(..., pattern=DATE_PATTERN)
    kind: Kind = "site"
    group: Optional[str] = Field(None, max_length=64)
    planned_days: Optional[int] = Field(None, ge=1, le=60)
    qty_planned: Optional[float] = Field(None, ge=0, le=MAX_QTY)
    unit: Optional[str] = Field(None, max_length=32)
    worker_ids: List[str] = Field(default_factory=list, max_length=50)


class UpdateItemSchema(BaseModel):
    title: Optional[str] = Field(None, max_length=500)
    start_date: Optional[str] = Field(None, pattern=DATE_PATTERN)
    group: Optional[str] = Field(None, max_length=64)
    planned_days: Optional[int] = Field(None, ge=1, le=60)
    qty_planned: Optional[float] = Field(None, ge=0, le=MAX_QTY)
    unit: Optional[str] = Field(None, max_length=32)
    worker_ids: Optional[List[str]] = Field(None, max_length=50)
    position: Optional[int] = Field(None, ge=0, le=100000)
    status: Optional[Status] = None
    reason_code: Optional[Reason] = None
    reason_note: Optional[str] = Field(None, max_length=1000)


class EntrySchema(BaseModel):
    qty_actual: Optional[float] = Field(None, ge=0, le=MAX_QTY)
    reason_code: Optional[Reason] = None
    reason_note: Optional[str] = Field(None, max_length=1000)
    note: Optional[str] = Field(None, max_length=1000)


class ShiftSchema(BaseModel):
    from_date: str = Field(..., pattern=DATE_PATTERN)


def _day(text: str) -> date:
    return datetime.strptime(text, "%Y-%m-%d").date()


def _num(value) -> Optional[float]:
    return None if value is None else float(value)


def _entry_out(e: LaborWeekPlanEntry) -> dict:
    return {
        "id": str(e.id),
        "date": e.date.isoformat(),
        "qty_actual": _num(e.qty_actual),
        "reason_code": e.reason_code,
        "reason_note": e.reason_note,
        "note": e.note,
    }


def _out(i: LaborWeekPlanItem) -> dict:
    return {
        "id": str(i.id),
        "project_id": str(i.project_id),
        "title": i.title,
        "kind": i.kind,
        "group": i.group,
        "start_date": i.start_date.isoformat(),
        "planned_days": i.planned_days,
        "qty_planned": _num(i.qty_planned),
        "unit": i.unit,
        "worker_ids": list(i.worker_ids),
        "status": i.status,
        "reason_code": i.reason_code,
        "reason_note": i.reason_note,
        "position": i.position,
        "entries": [_entry_out(e) for e in i.entries],
        # Sum of the days' quantities (null when no day has one) and the star.
        "qty_actual_total": _num(i.qty_actual_total),
        "over_plan": i.over_plan,
        "updated_at": i.updated_at.isoformat() if i.updated_at else "",
    }


def _write(action):
    """Run a write and turn the use cases' errors into the API's error shape."""
    try:
        return jsonify(_out(action()))
    except LaborWeekPlanNotFound:
        return _error_response("NotFound", "Item not found", 404)
    except ValueError as e:
        return _error_response("ValidationError", str(e), 400)


@labor_bp.route("/projects/<project_id>/labor-week-plan", methods=["GET"])
@openapi_doc(summary="List the weekly labor plan tasks of a project", tags=["labor"])
@jwt_required()
@require_permission("project:read")
def list_labor_week_plan(project_id: str):
    try:
        pid = UUID(project_id)
        date_from = _day(request.args.get("from", ""))
        date_to = _day(request.args.get("to", ""))
        usecases = get_container().labor_week_plan_usecases
        items = usecases.list(pid, date_from, date_to)
        groups = usecases.groups(pid)
    except ValueError as e:
        return _error_response("ValidationError", str(e), 400)
    return jsonify({"items": [_out(i) for i in items], "groups": groups})


@labor_bp.route("/projects/<project_id>/labor-week-plan", methods=["POST"])
@openapi_doc(summary="Add a task to the weekly labor plan", request=CreateItemSchema, tags=["labor"])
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
            data.title,
            _day(data.start_date),
            created_by=UUID(user_id) if user_id else None,
            kind=data.kind,
            group=data.group,
            planned_days=data.planned_days,
            qty_planned=data.qty_planned,
            unit=data.unit,
            worker_ids=data.worker_ids,
        )
    except ValueError as e:
        return _error_response("ValidationError", str(e), 400)
    return jsonify(_out(item)), 201


@labor_bp.route("/projects/<project_id>/labor-week-plan/<item_id>", methods=["PATCH"])
@openapi_doc(summary="Update or rate a weekly labor plan task", request=UpdateItemSchema, tags=["labor"])
@jwt_required()
@limiter.limit("120 per minute")
@require_permission("project:manage_labor")
def update_labor_week_plan_item(project_id: str, item_id: str):
    try:
        data = UpdateItemSchema.model_validate(request.get_json() or {})
    except ValidationError as e:
        return _validation_error_response(e)
    changes = data.model_dump(exclude_unset=True)

    def run():
        if changes.get("start_date"):
            changes["start_date"] = _day(changes["start_date"])
        else:
            changes.pop("start_date", None)
        return get_container().labor_week_plan_usecases.update(UUID(project_id), UUID(item_id), **changes)

    return _write(run)


@labor_bp.route("/projects/<project_id>/labor-week-plan/<item_id>", methods=["DELETE"])
@openapi_doc(summary="Delete a weekly labor plan task", tags=["labor"])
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


@labor_bp.route("/projects/<project_id>/labor-week-plan/<item_id>/entries/<day>", methods=["PUT"])
@openapi_doc(summary="Log a day of a weekly plan task (adds the day if missing)", request=EntrySchema, tags=["labor"])
@jwt_required()
@limiter.limit("240 per minute")
@require_permission("project:manage_labor")
def upsert_labor_week_plan_entry(project_id: str, item_id: str, day: str):
    try:
        data = EntrySchema.model_validate(request.get_json(silent=True) or {})
    except ValidationError as e:
        return _validation_error_response(e)
    changes = data.model_dump(exclude_unset=True)
    return _write(
        lambda: get_container().labor_week_plan_usecases.upsert_entry(
            UUID(project_id), UUID(item_id), _day(day), **changes
        )
    )


@labor_bp.route("/projects/<project_id>/labor-week-plan/<item_id>/entries/<day>", methods=["DELETE"])
@openapi_doc(summary="Remove a day from a weekly plan task", tags=["labor"])
@jwt_required()
@limiter.limit("120 per minute")
@require_permission("project:manage_labor")
def delete_labor_week_plan_entry(project_id: str, item_id: str, day: str):
    return _write(
        lambda: get_container().labor_week_plan_usecases.delete_entry(UUID(project_id), UUID(item_id), _day(day))
    )


@labor_bp.route("/projects/<project_id>/labor-week-plan/<item_id>/shift", methods=["POST"])
@openapi_doc(summary="Push the days of a task from a date one working day forward", request=ShiftSchema, tags=["labor"])
@jwt_required()
@limiter.limit("120 per minute")
@require_permission("project:manage_labor")
def shift_labor_week_plan_item(project_id: str, item_id: str):
    try:
        data = ShiftSchema.model_validate(request.get_json() or {})
    except ValidationError as e:
        return _validation_error_response(e)
    return _write(
        lambda: get_container().labor_week_plan_usecases.shift(UUID(project_id), UUID(item_id), _day(data.from_date))
    )
