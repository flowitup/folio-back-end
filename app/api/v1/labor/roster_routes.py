"""Day roster route (D3): name, presence, hours, day type — never money.

See `app.application.labor.get_day_roster_usecase` for why this endpoint
answers 404 to any caller who is not assigned to the project, a company
admin of its owning company, or a platform `*:*` holder, instead of the
usual 403 the rest of the project-scoped API returns for a related-but-
unauthorized caller — the roster's very existence must not leak to someone
who has no relationship to the project at all.

B8 (owner 11:40, `po.md` §12): a restricted member (see
`app.api.v1.projects.labor_scope.labor_scope_for`: no `project:manage_labor`,
no `project:view_pay`) sees today's crew of the site only — the workers with
an attendance entry dated today (logged or waiting for approval); a worker
with no entry is not listed. On any other day such a caller sees their own
line only, and only when it has an entry. Managers, administrators and
`view_pay` holders get the whole roster, as before.
"""

from __future__ import annotations

from datetime import date
from uuid import UUID

from flask import jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from pydantic import ValidationError

from app.api.openapi import openapi_doc
from app.api.v1.labor import labor_bp
from app.api.v1.labor._labor_validation_error_helper import _error_response
from app.api.v1.labor._labor_validation_error_helper import parse_iso_date as _parse_date
from app.api.v1.labor.roster_schemas import RosterQuery, RosterResponse, RosterRowResponse
from app.api.v1.projects.decorators import _is_platform_admin
from app.api.v1.projects.labor_scope import LaborScope, labor_scope_for
from app.application.labor.get_day_roster_usecase import STATUS_ABSENT, GetDayRosterRequest, RosterRow
from app.domain.time import business_today
from wiring import get_container


@labor_bp.route("/projects/<project_id>/labor/roster", methods=["GET"])
@openapi_doc(
    summary="Day roster for a project: name, presence, hours, day type (never pay)",
    query=RosterQuery,
    responses={200: RosterResponse},
    tags=["labor"],
)
@jwt_required()
def get_day_roster(project_id: str):
    """Return the day roster, or 404 when the caller has no relation to the project.

    Deliberately NOT decorated with `require_project_access` / `require_permission`
    — both answer 403 for an unrelated caller, which confirms the project exists.
    The tenant check (assigned OR company admin OR platform `*:*`) lives entirely
    in `GetDayRosterUseCase`, evaluated against `AuthzReaderPort` only (never the
    caller's raw JWT `permissions` claim), so a stale/legacy global-role claim
    cannot substitute for an actual company relationship.
    """
    try:
        project_uuid = UUID(project_id)
    except ValueError:
        return _error_response("NotFound", f"Project {project_id} not found", 404)

    try:
        query = RosterQuery(date=request.args.get("date", ""))
    except ValidationError:
        return _error_response("ValidationError", "Missing or invalid ?date=YYYY-MM-DD", 400)

    try:
        target_date = _parse_date(query.date)
    except ValueError as e:
        return _error_response("ValidationError", str(e), 400)

    usecase = get_container().get_day_roster_usecase
    if usecase is None:
        raise RuntimeError("get_day_roster_usecase not wired in container")

    rows = usecase.execute(
        GetDayRosterRequest(
            project_id=project_uuid,
            date=target_date,
            caller_user_id=UUID(str(get_jwt_identity())),
            is_platform_admin=_is_platform_admin(),
        )
    )
    if rows is None:
        return _error_response("NotFound", f"Project {project_id} not found", 404)

    scope = labor_scope_for(project_uuid)
    if scope.restricted:
        rows = _todays_crew_only(rows, scope, target_date)

    return jsonify(
        RosterResponse(
            rows=[
                RosterRowResponse(
                    worker_id=str(r.worker_id),
                    name=r.name,
                    status=r.status,
                    hours=r.hours,
                    day_type=r.day_type,
                )
                for r in rows
            ]
        ).model_dump()
    )


def _todays_crew_only(rows: list[RosterRow], scope: LaborScope, target_date: date) -> list[RosterRow]:
    """B8: what a restricted member may see of the day's roster.

    A row is kept only when the worker has an entry that day (status present or
    pending; "absent" is the use case's row for a worker with no entry), and,
    on a day other than today, only the caller's own line. "Today" is
    `business_today()`, the date the attendance routes already use.
    """
    is_today = target_date == business_today()
    return [row for row in rows if row.status != STATUS_ABSENT and (is_today or scope.allows_worker(row.worker_id))]
