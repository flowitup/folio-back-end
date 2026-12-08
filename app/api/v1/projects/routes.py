"""Project API routes."""

import logging
from decimal import Decimal
from uuid import UUID

from flask import jsonify, request
from flask_jwt_extended import jwt_required, get_jwt_identity
from pydantic import ValidationError

from app.api._helpers.pydantic_errors import validation_message

from app.api.v1._company_activity import notify_admins
from app.application.push.project_label import project_label
from app.api.openapi import openapi_doc
from app.api.v1.projects import projects_bp
from app.api.v1.projects.schemas import (
    CreateProjectRequest,
    UpdateProjectRequest,
    ProjectResponse,
    ProjectListResponse,
    ErrorResponse,
    ProjectUserResponse,
    ProjectUsersListResponse,
)
from app.api.v1.projects.decorators import (
    require_permission,
    can_read_project,
    can_mutate_project,
    _effective_perms_for,
    _has_permission,
    _is_platform_admin,
)
from app.application.billing.ports import admin_company_ids
from app.application.invoice.dtos import money
from app.application.projects import CreateProjectRequest as CreateDTO
from app.application.projects.assignments import (
    AssignmentForbiddenError,
    ProjectCompanyUnresolvedError,
    TargetIsCompanyAdminError,
    TargetNotCompanyMemberError,
)
from app.application.projects.ports import ProjectSpent
from app.domain.authz.resolver import effective_permissions as _authz_effective_permissions
from app.domain.entities.project_membership import ProjectMembership
from app.domain.exceptions.project_exceptions import ProjectNotFoundError, InvalidProjectDataError
from app.infrastructure.rate_limiter import limiter
from wiring import get_container

logger = logging.getLogger(__name__)

# Zero rollup for projects with no spend, or when the reader is not wired.
_NO_SPEND = ProjectSpent(
    total=Decimal("0"),
    invoiced=Decimal("0"),
    by_credits=Decimal("0"),
    personal=Decimal("0"),
    labor_accrued=Decimal("0"),
    labor_paid=Decimal("0"),
    labor_unpaid=Decimal("0"),
    personal_by_type={},
)


def _spent_for(spent_map: dict, project_id: UUID) -> ProjectSpent:
    """Look up a project's spend rollup, defaulting to zero on every figure."""
    return spent_map.get(project_id, _NO_SPEND)


def _spend_visible(perms: list) -> bool:
    """Spend rollups need `project:manage_labor` or `project:view_pay`.

    Project ownership grants nothing on its own (D6): an owner sees money
    exactly like any other manager, through the resolver.
    """
    return _has_permission(perms, "project:manage_labor") or _has_permission(perms, "project:view_pay")


def _budget_visible(perms: list) -> bool:
    """The budget is the financing side, gated on its own `project:view_budget`.

    Split from `_spend_visible` on purpose: a manager runs what the project
    spends but not what funds it, so they read every spend figure and none of
    the budget. Admins hold the permission company-wide; anyone else needs a D8
    grant.
    """
    return _has_permission(perms, "project:view_budget")


def _spend_fields(rollup: ProjectSpent) -> dict:
    """Serialize a spend rollup into the ProjectResponse money fields, rounded to cents like the ledger."""
    return {
        "spent": money(rollup.total),
        "spent_invoiced": money(rollup.invoiced),
        "spent_by_credits": money(rollup.by_credits),
        "spent_personal": money(rollup.personal),
        "labor_accrued": money(rollup.labor_accrued),
        "labor_paid": money(rollup.labor_paid),
        "labor_unpaid": money(rollup.labor_unpaid),
        "personal_by_type": {k: money(v) for k, v in rollup.personal_by_type.items()},
        "spent_unassigned": money(rollup.unassigned),
        "unassigned_by_type": {k: money(v) for k, v in rollup.unassigned_by_type.items()},
    }


@projects_bp.route("", methods=["GET"])
@openapi_doc(summary="List projects for current user", tags=["projects"])
@jwt_required()
def list_projects():
    """List projects visible to current user.

    Visible = every project of a company the caller administers ∪ the projects
    they are assigned to ∪ everything for platform ops. The list is its own
    authorization: it is scoped per caller, so it carries no
    `require_permission` gate (there is no project to resolve one against) and
    answers an empty list to a caller who can see nothing.
    """
    container = get_container()
    user_id = get_jwt_identity()
    is_platform_admin = _is_platform_admin()
    admin_ids = admin_company_ids(container.user_company_access_repo, UUID(user_id)) if not is_platform_admin else []

    projects = container.list_projects_usecase.execute(
        UUID(user_id), admin_company_ids=admin_ids, is_platform_admin=is_platform_admin
    )

    # Batch-load budget+source from project entities (carried via repo→entity)
    # and spent via a single aggregation call (no N+1).
    from app.infrastructure.database.models.project import ProjectModel
    from app import db

    project_ids = [UUID(str(p.id)) for p in projects]

    # Prime the per-request authz-reader cache with everything the resolver
    # needs for the whole list — project→company, the caller's assignments and
    # their D8 rows — in three queries instead of three per project. No-op if
    # authz_reader isn't wired or doesn't support preloading (a minimal test
    # double).
    if project_ids and container.authz_reader is not None:
        preload = getattr(container.authz_reader, "preload_for_projects", None)
        if preload is not None:
            preload(UUID(user_id), project_ids)

    spent_map = {}
    if project_ids and container.project_spent_reader is not None:
        spent_map = container.project_spent_reader.sum_spent_by_projects(project_ids)

    # Fetch budget, company_id and invoice_prefix from the DB models (not exposed via ProjectSummary DTO).
    budget_map: dict = {}
    company_id_map: dict = {}
    prefix_map: dict = {}
    created_map: dict = {}
    if project_ids:
        rows = (
            db.session.query(
                ProjectModel.id,
                ProjectModel.budget,
                ProjectModel.budget_source,
                ProjectModel.company_id,
                ProjectModel.invoice_prefix,
                ProjectModel.created_at,
            )
            .filter(ProjectModel.id.in_(project_ids))
            .all()
        )
        for row in rows:
            budget_map[row.id] = (row.budget, row.budget_source)
            company_id_map[row.id] = str(row.company_id) if row.company_id else None
            prefix_map[row.id] = row.invoice_prefix
            created_map[row.id] = row.created_at.isoformat() if row.created_at else ""

    # Company admins open every project of their company, so they belong in each team count.
    from app.infrastructure.database.company_admins import active_admin_ids_by_company, team_size

    admins_by_company = active_admin_ids_by_company(db.session, company_id_map.values())

    user_uuid = UUID(user_id)
    items = []
    for p in projects:
        pid = UUID(str(p.id))
        perms = sorted(_effective_perms_for(pid, user_uuid))
        # A row the caller cannot open is not part of their list: ownership and
        # a bare assignment row no longer imply a company role, so the query's
        # visibility clauses can still surface a project the resolver refuses
        # (403 on every one of its routes). Filtering here also keeps `total`
        # honest.
        if not _has_permission(perms, "project:read"):
            continue
        spend_visible = _spend_visible(perms)
        budget_visible = _budget_visible(perms)
        items.append(
            ProjectResponse(
                id=p.id,
                name=p.name,
                address=p.address,
                owner_id=p.owner_id,
                user_count=team_size(p.user_ids, admins_by_company.get(company_id_map.get(pid) or "")),
                created_at=created_map.get(pid, ""),
                company_id=company_id_map.get(pid),
                # Same value the detail endpoint returns, so a client seeding its
                # settings form from the list shows the saved prefix.
                invoice_prefix=prefix_map.get(pid),
                my_permissions=perms,
                budget=(
                    float(budget_map[pid][0])
                    if budget_visible and budget_map.get(pid, (None,))[0] is not None
                    else None
                ),
                budget_source=budget_map.get(pid, (None, None))[1] if budget_visible else None,
                **_spend_fields(_spent_for(spent_map, pid) if spend_visible else _NO_SPEND),
            )
        )
    return jsonify(ProjectListResponse(projects=items, total=len(items)).model_dump())


@projects_bp.route("", methods=["POST"])
@openapi_doc(
    summary="Create a new project",
    request=CreateProjectRequest,
    responses={201: ProjectResponse},
    tags=["projects"],
)
@jwt_required()
@limiter.limit("10 per minute")
def create_project():
    """Create a new project.

    `project:create` is meaningful only *per company*. Company resolution:
      1. body `company_id`, if given — must be a company the caller admins
         (403 otherwise; platform ops may name any existing company).
      2. else the caller's primary company, if they admin it.
      3. else the single company the caller admins.
      4. else 400 — every project belongs to a company (`projects.company_id`
         is NOT NULL), so there is no orphan path, not even for platform ops.
    `project:create` is then required from the resolver for the resolved
    company. The creator is assigned to the new project so that, with the
    owner bypass gone (D6), they keep working on it and see it in
    `GET /projects`.
    """
    try:
        data = CreateProjectRequest.model_validate(request.get_json())
    except ValidationError as e:
        return (
            jsonify(
                ErrorResponse(
                    error="ValidationError",
                    message=validation_message(e),
                    status_code=400,
                ).model_dump()
            ),
            400,
        )

    container = get_container()
    user_id = UUID(get_jwt_identity())
    is_platform_admin = _is_platform_admin()
    access_repo = container.user_company_access_repo
    admin_ids = admin_company_ids(access_repo, user_id)

    target_company_id: "UUID | None" = None
    if data.company_id:
        try:
            body_company_id = UUID(data.company_id)
        except ValueError:
            return (
                jsonify(
                    ErrorResponse(error="ValidationError", message="Invalid company_id", status_code=400).model_dump()
                ),
                400,
            )
        if body_company_id not in admin_ids and not is_platform_admin:
            return (
                jsonify(
                    ErrorResponse(
                        error="Forbidden", message="Not an admin of that company", status_code=403
                    ).model_dump()
                ),
                403,
            )
        target_company_id = body_company_id
    else:
        if access_repo is not None:
            for access in access_repo.list_for_user(user_id):
                if access.is_primary and access.company_id in admin_ids:
                    target_company_id = access.company_id
                    break
        if target_company_id is None and len(admin_ids) == 1:
            target_company_id = admin_ids[0]
        if target_company_id is None:
            return (
                jsonify(
                    ErrorResponse(
                        error="ValidationError",
                        message="No company to attach this project to — pass company_id",
                        status_code=400,
                    ).model_dump()
                ),
                400,
            )

    # A non-admin's body_company_id is already rejected above (it can never be
    # in admin_ids for a company that doesn't exist), but a platform admin
    # skips that check entirely — validate existence here so a bogus id 400s
    # instead of hitting the projects.company_id FK constraint inside
    # create_project_usecase (a 500).
    if container.company_repo is not None and container.company_repo.find_by_id(target_company_id) is None:
        return (
            jsonify(
                ErrorResponse(
                    error="ValidationError", message="company_id does not exist", status_code=400
                ).model_dump()
            ),
            400,
        )
    reader = container.authz_reader
    perms = (
        _authz_effective_permissions(reader, user_id, company_id=target_company_id, is_platform_admin=is_platform_admin)
        if reader is not None
        else (frozenset({"*:*"}) if is_platform_admin else frozenset())
    )
    if not _has_permission(list(perms), "project:create"):
        return jsonify(ErrorResponse(error="Forbidden", message="Access denied", status_code=403).model_dump()), 403

    try:
        result = container.create_project_usecase.execute(
            CreateDTO(
                name=data.name,
                address=data.address,
                owner_id=user_id,
                budget=data.budget,
                budget_source=data.budget_source,
                company_id=target_company_id,
            )
        )
    except InvalidProjectDataError as e:
        return jsonify(ErrorResponse(error="ValidationError", message=str(e), status_code=400).model_dump()), 400

    # Assign the creator to their own project: with the owner bypass gone (D6)
    # the assignment row is what lets a company manager keep working on it, and
    # what makes the project show up in their `GET /projects`.
    creator_assigned = False
    if container.project_membership_repo is not None:
        creator_assigned = container.project_membership_repo.add(
            ProjectMembership.create(user_id=user_id, project_id=UUID(result.id))
        )
        # ProjectMembership.add() only flushes (mirrors BulkAddExistingUserUseCase);
        # commit explicitly so the row survives past this request's teardown.
        from app import db as _db

        _db.session.commit()

    # Every other active admin of the company joins the new project too, so the
    # team list and member count match what they can already open.
    admins_added = 0
    if creator_assigned and container.project_membership_repo is not None and target_company_id is not None:
        from sqlalchemy import select as _select

        from app.domain.companies.roles import CompanyRole
        from app.infrastructure.database.models import UserCompanyAccessModel, UserModel

        other_admin_ids = (
            _db.session.execute(
                _select(UserCompanyAccessModel.user_id)
                .join(UserModel, UserModel.id == UserCompanyAccessModel.user_id)
                .where(
                    UserCompanyAccessModel.company_id == target_company_id,
                    UserCompanyAccessModel.role == CompanyRole.ADMIN.value,
                    UserCompanyAccessModel.user_id != user_id,
                    UserModel.is_active.is_(True),
                )
            )
            .scalars()
            .all()
        )
        for admin_id in other_admin_ids:
            if container.project_membership_repo.add(
                ProjectMembership.create(user_id=admin_id, project_id=UUID(result.id), invited_by=user_id)
            ):
                admins_added += 1
        _db.session.commit()

    roster = container.enroll_company_workers_usecase
    if roster is not None:
        roster.after_project_created(UUID(result.id))

    notify_admins("project_created", "", project_id=result.id)
    new_perms = sorted(_effective_perms_for(UUID(result.id), user_id))
    return (
        jsonify(
            ProjectResponse(
                id=result.id,
                name=result.name,
                address=result.address,
                owner_id=result.owner_id,
                user_count=(1 + admins_added) if creator_assigned else 0,
                created_at=result.created_at,
                company_id=result.company_id,
                invoice_prefix=result.invoice_prefix,
                my_permissions=new_perms,
                budget=float(result.budget) if result.budget is not None else None,
                budget_source=result.budget_source,
                spent=0,
            ).model_dump()
        ),
        201,
    )


def _team_size_for(user_ids, company_id: "str | None") -> int:
    """Assigned people plus the company's active admins (who open every project), each once."""
    from app import db
    from app.infrastructure.database.company_admins import active_admin_ids_by_company, team_size

    admins = active_admin_ids_by_company(db.session, [company_id]) if company_id else {}
    return team_size(user_ids or [], admins.get(str(company_id)) if company_id else None)


def _company_id_of(project_id: UUID) -> "str | None":
    """company_id from the DB model (not exposed on the domain entity)."""
    from app import db
    from app.infrastructure.database.models.project import ProjectModel

    db_row = db.session.get(ProjectModel, project_id)
    return str(db_row.company_id) if db_row and db_row.company_id else None


@projects_bp.route("/<project_id>", methods=["GET"])
@openapi_doc(summary="Get a single project by ID", responses={200: ProjectResponse}, tags=["projects"])
@jwt_required()
@require_permission("project:read")
def get_project(project_id: str):
    """Get a single project by ID."""
    container = get_container()
    user_id = UUID(get_jwt_identity())

    try:
        project = container.get_project_usecase.execute(UUID(project_id))
    except ProjectNotFoundError:
        return (
            jsonify(
                ErrorResponse(error="NotFound", message=f"Project {project_id} not found", status_code=404).model_dump()
            ),
            404,
        )

    if not can_read_project(project, user_id):
        return jsonify(ErrorResponse(error="Forbidden", message="Access denied", status_code=403).model_dump()), 403

    company_id_str = _company_id_of(project.id)

    # Compute spent for this single project.
    container = get_container()
    spent_rollup = _NO_SPEND
    if container.project_spent_reader is not None:
        spent_map = container.project_spent_reader.sum_spent_by_projects([project.id])
        spent_rollup = _spent_for(spent_map, project.id)

    perms = sorted(_effective_perms_for(project.id, user_id))
    spend_visible = _spend_visible(perms)
    budget_visible = _budget_visible(perms)
    return jsonify(
        ProjectResponse(
            id=str(project.id),
            name=project.name,
            address=project.address,
            owner_id=str(project.owner_id),
            user_count=_team_size_for(project.user_ids, company_id_str),
            created_at=project.created_at.isoformat(),
            company_id=company_id_str,
            invoice_prefix=project.invoice_prefix,
            my_permissions=perms,
            budget=float(project.budget) if budget_visible and project.budget is not None else None,
            budget_source=project.budget_source if budget_visible else None,
            **_spend_fields(spent_rollup if spend_visible else _NO_SPEND),
        ).model_dump()
    )


@projects_bp.route("/<project_id>", methods=["PUT"])
@openapi_doc(
    summary="Update an existing project",
    request=UpdateProjectRequest,
    responses={200: ProjectResponse},
    tags=["projects"],
)
@jwt_required()
@limiter.limit("10 per minute")
@require_permission("project:update")
def update_project(project_id: str):
    """Update an existing project."""
    try:
        data = UpdateProjectRequest.model_validate(request.get_json())
    except ValidationError as e:
        return (
            jsonify(
                ErrorResponse(
                    error="ValidationError",
                    message=validation_message(e),
                    status_code=400,
                ).model_dump()
            ),
            400,
        )

    container = get_container()
    user_id = UUID(get_jwt_identity())

    # Load project first to check ownership before mutating
    try:
        existing = container.get_project_usecase.execute(UUID(project_id))
    except ProjectNotFoundError:
        return (
            jsonify(
                ErrorResponse(error="NotFound", message=f"Project {project_id} not found", status_code=404).model_dump()
            ),
            404,
        )

    if not can_mutate_project(existing, user_id):
        return jsonify(ErrorResponse(error="Forbidden", message="Access denied", status_code=403).model_dump()), 403

    perms = sorted(_effective_perms_for(UUID(project_id), user_id))
    budget_visible = _budget_visible(perms)
    spend_visible = _spend_visible(perms)
    # Writing a figure you are not allowed to read would let a manager overwrite
    # the owner's budget blind, so the write follows the read.
    if not budget_visible and ({"budget", "budget_source"} & data.model_fields_set):
        return (
            jsonify(
                ErrorResponse(
                    error="Forbidden",
                    message="Changing the budget requires project:view_budget",
                    status_code=403,
                ).model_dump()
            ),
            403,
        )

    try:
        result = container.update_project_usecase.execute(
            UUID(project_id),
            name=data.name,
            address=data.address,
            invoice_prefix=data.invoice_prefix,
            budget=data.budget,
            budget_source=data.budget_source,
            provided_fields=data.model_fields_set,
        )
    except InvalidProjectDataError as e:
        return jsonify(ErrorResponse(error="ValidationError", message=str(e), status_code=400).model_dump()), 400

    # Compute spent for the updated project.
    spent_rollup = _NO_SPEND
    if container.project_spent_reader is not None:
        spent_map = container.project_spent_reader.sum_spent_by_projects([result.id])
        spent_rollup = _spent_for(spent_map, result.id)

    return jsonify(
        ProjectResponse(
            id=str(result.id),
            name=result.name,
            address=result.address,
            owner_id=str(result.owner_id),
            user_count=_team_size_for(result.user_ids, _company_id_of(result.id)),
            created_at=result.created_at.isoformat(),
            company_id=_company_id_of(result.id),
            invoice_prefix=result.invoice_prefix,
            my_permissions=perms,
            budget=float(result.budget) if budget_visible and result.budget is not None else None,
            budget_source=result.budget_source if budget_visible else None,
            **_spend_fields(spent_rollup if spend_visible else _NO_SPEND),
        ).model_dump()
    )


@projects_bp.route("/<project_id>", methods=["DELETE"])
@openapi_doc(summary="Delete a project", tags=["projects"])
@jwt_required()
@limiter.limit("5 per minute")
@require_permission("project:delete")
def delete_project(project_id: str):
    """Delete a project."""
    container = get_container()
    user_id = UUID(get_jwt_identity())

    try:
        project = container.get_project_usecase.execute(UUID(project_id))
    except ProjectNotFoundError:
        return (
            jsonify(
                ErrorResponse(error="NotFound", message=f"Project {project_id} not found", status_code=404).model_dump()
            ),
            404,
        )

    if not can_mutate_project(project, user_id, "project:delete"):
        return jsonify(ErrorResponse(error="Forbidden", message="Access denied", status_code=403).model_dump()), 403

    container.delete_project_usecase.execute(UUID(project_id))
    # Bell entries about the project would only lead to "page not found" now.
    if container.notification_event_repository is not None:
        try:
            container.notification_event_repository.delete_matching(match={"project_id": str(project_id)})
        except Exception:
            logger.exception("bell cleanup failed for deleted project %s", project_id)
    # The project row is gone, so name it and its company here rather than letting the notifier look it up.
    notify_admins("project_deleted", project_label(project), company_id=getattr(project, "company_id", None))
    return "", 204


@projects_bp.route("/<project_id>/users", methods=["GET"])
@openapi_doc(summary="Get users assigned to a project", tags=["projects"])
@jwt_required()
@require_permission("project:read")
def get_project_users(project_id: str):
    """Get users assigned to a project."""
    container = get_container()
    user_id = UUID(get_jwt_identity())

    try:
        project = container.get_project_usecase.execute(UUID(project_id))
    except ProjectNotFoundError:
        return (
            jsonify(
                ErrorResponse(error="NotFound", message=f"Project {project_id} not found", status_code=404).model_dump()
            ),
            404,
        )

    if not can_read_project(project, user_id):
        return jsonify(ErrorResponse(error="Forbidden", message="Access denied", status_code=403).model_dump()), 403

    users = container.project_repository.get_project_users(UUID(project_id))
    # D1: a worker of this site does not read the others' e-mail (see _contact_hidden).
    hidden = _contact_hidden(UUID(project_id), user_id)

    return jsonify(
        ProjectUsersListResponse(
            users=[ProjectUserResponse(id=str(u[0]), email=None if hidden(u[0]) else u[1]) for u in users],
            total=len(users),
        ).model_dump()
    )


def _contact_hidden(project_id: UUID, caller_id: UUID):
    """D1, scope A (owner card answered 17:36Z): a worker gets the site's team by name and role only.

    A worker ("thợ") of this site is a caller in B8's restricted scope (no ``project:manage_labor``,
    no ``project:view_pay``) who is ALSO linked to a worker row of this site
    (``labor_scope.caller_is_site_worker``). For such a caller the e-mail and the phone of the other
    rows are left out; the caller's own row stays whole. Everyone else reads every contact as
    before: company admins, managers, ``view_pay`` holders, and a plain member who is not linked
    to a worker row of this site (linked elsewhere or nowhere).

    Returns a predicate on a row's user id: True when that row's e-mail and phone are left out.
    """
    from app.api.v1.projects.labor_scope import caller_is_site_worker

    if not caller_is_site_worker(project_id):
        return lambda _row_user_id: False
    # Ids compared without dashes: on SQLite the raw members query reads them as 32 hex characters.
    return lambda row_user_id: str(row_user_id).replace("-", "") != str(caller_id).replace("-", "")


@projects_bp.route("/<project_id>/users", methods=["POST"])
@openapi_doc(summary="DEPRECATED — invite-only signup is the only membership-creation path", tags=["projects"])
@jwt_required()
def add_user_to_project(project_id: str):
    """DEPRECATED — invite-only signup is the only membership-creation path.

    Replaced by ``POST /api/v1/invitations {project_id, email}`` for outsiders
    and ``PUT /projects/<id>/assignments/<user_id>`` for existing company
    members. Returns 410 Gone for any caller. Kept registered (rather than
    removed) so legacy clients receive a clear deprecation signal instead of a
    silent 404.
    """
    return (
        jsonify(
            ErrorResponse(
                error="Gone",
                message=(
                    "POST /projects/<id>/users is deprecated. Use "
                    "POST /api/v1/invitations with {project_id, email} instead."
                ),
                status_code=410,
            ).model_dump()
        ),
        410,
    )


@projects_bp.route("/<uuid:project_id>/members", methods=["GET"])
@openapi_doc(summary="Return the people assigned to a project with their company role", tags=["projects"])
@jwt_required()
@limiter.limit("60 per minute")
def get_project_members(project_id: UUID):
    """Return the people assigned to a project. Requires read access to the project.

    ``role_name`` is the member's **company** role (`admin` | `manager` |
    `member`) — an assignment itself carries no role. It is null when the
    project has no company or the person is no longer attached to it.
    """
    from sqlalchemy import bindparam, text

    from app.infrastructure.database.models.project import ProjectModel

    container = get_container()
    user_id = UUID(get_jwt_identity())

    try:
        project = container.get_project_usecase.execute(project_id)
    except ProjectNotFoundError:
        return (
            jsonify(
                ErrorResponse(error="NotFound", message=f"Project {project_id} not found", status_code=404).model_dump()
            ),
            404,
        )

    # Reading the member list needs read access to the project itself.
    if not can_read_project(project, user_id):
        return jsonify(ErrorResponse(error="Forbidden", message="Access denied", status_code=403).model_dump()), 403

    from app import db

    reader = container.authz_reader
    company_id = reader.project_company_id(project_id) if reader is not None else None

    rows = db.session.execute(
        text(
            """
            SELECT u.id, u.email, u.display_name, uca.role AS role_name, up.assigned_at, u.phone
            FROM user_projects up
            JOIN users u ON u.id = up.user_id
            LEFT JOIN user_company_access uca
                   ON uca.user_id = up.user_id AND uca.company_id = :cid
            WHERE up.project_id = :pid
            ORDER BY up.assigned_at
            """
        ).bindparams(
            # Typed binds, so the ids match however the dialect stores a UUID.
            bindparam("pid", type_=ProjectModel.id.type),
            bindparam("cid", type_=ProjectModel.company_id.type),
        ),
        {"pid": project_id, "cid": company_id},
    ).fetchall()

    # Company admins open every project of their company with or without a row (rows exist
    # only for the admins present when the project was created), so the team lists them too.
    if company_id is not None:
        from app.infrastructure.database.company_admins import active_admin_ids_by_company

        listed = {str(row[0]) for row in rows}
        missing = active_admin_ids_by_company(db.session, [company_id]).get(str(company_id), set()) - listed
        if missing:
            from app.infrastructure.database.models import UserCompanyAccessModel, UserModel

            extra = (
                db.session.query(
                    UserModel.id,
                    UserModel.email,
                    UserModel.display_name,
                    UserCompanyAccessModel.role,
                    UserCompanyAccessModel.attached_at,
                    UserModel.phone,
                )
                .join(UserCompanyAccessModel, UserCompanyAccessModel.user_id == UserModel.id)
                .filter(
                    UserCompanyAccessModel.company_id == company_id,
                    UserModel.id.in_([UUID(m) for m in missing]),
                )
                .order_by(UserCompanyAccessModel.attached_at)
                .all()
            )
            rows = list(rows) + list(extra)

    # D1: a worker of this site reads names and roles only (see _contact_hidden); same keys.
    hidden = _contact_hidden(project_id, user_id)
    members = [
        {
            "user_id": str(row[0]),
            "email": None if hidden(row[0]) else row[1],
            "display_name": row[2],
            "role_name": row[3],
            # A raw text() read hands back a string on SQLite and a datetime on Postgres.
            "joined_at": (row[4].isoformat() if hasattr(row[4], "isoformat") else row[4]) if row[4] else None,
            # Phone-only accounts carry a placeholder email; the phone is what
            # identifies them, so clients can show it instead.
            "phone": None if hidden(row[0]) else row[5],
            # Company admins reach every project of the company: they cannot be removed from one.
            "is_company_admin": row[3] == "admin",
        }
        for row in rows
    ]
    return jsonify({"members": members, "total": len(members)}), 200


@projects_bp.route("/<project_id>/users/<user_id>", methods=["DELETE"])
@openapi_doc(summary="Remove a user from a project", tags=["projects"])
@jwt_required()
@require_permission("project:manage_users")
def remove_user_from_project(project_id: str, user_id: str):
    """Remove a user from a project.

    Legacy twin of DELETE /projects/<id>/assignments/<user_id>, with the same
    rules: a company admin may remove anyone, a manager assigned to the project
    only a company `member`. The one extra case kept here is a company admin
    clearing someone who no longer belongs to the project's company (the
    assignments route answers 404 for them, and the web falls back to this one).
    """
    from app import db

    def _error(status: int, error: str, message: str):
        return jsonify(ErrorResponse(error=error, message=message, status_code=status).model_dump()), status

    container = get_container()
    caller_id = UUID(get_jwt_identity())

    try:
        project_uuid = UUID(project_id)
    except ValueError:
        return _error(404, "NotFound", f"Project {project_id} not found")
    try:
        target_uuid = UUID(user_id)
    except ValueError:
        return _error(404, "NotFound", f"User {user_id} not found")

    try:
        project = container.get_project_usecase.execute(project_uuid)
    except ProjectNotFoundError:
        return _error(404, "NotFound", f"Project {project_id} not found")

    if not can_mutate_project(project, caller_id, "project:manage_users"):
        return _error(403, "Forbidden", "Access denied")

    removed = True
    try:
        container.unassign_project_member_usecase.execute(caller_id, project_uuid, target_uuid)
    except ProjectCompanyUnresolvedError:
        return _error(404, "NotFound", f"Project {project_id} not found")
    except AssignmentForbiddenError as exc:
        return _error(403, "Forbidden", str(exc))
    except TargetIsCompanyAdminError:
        return _error(
            409,
            "CompanyAdmin",
            "A company admin has access to every project of the company and cannot be removed from one",
        )
    except TargetNotCompanyMemberError:
        if container.authz_reader.company_role_for(caller_id, project.company_id) != "admin":
            return _error(403, "Forbidden", "A manager may only assign or unassign a company 'member'")
        # Only someone who was actually on the project is told they were removed.
        removed = container.project_membership_repo.remove(target_uuid, project_uuid)
        # Out of the company: they cannot open the project, so their tasks go back to "unassigned".
        if container.task_repository is not None:
            container.task_repository.clear_assignee(project_uuid, target_uuid)
    db.session.commit()

    notifier = container.membership_push_notifier
    if notifier is not None and removed:
        notifier.notify(
            "project_member_removed",
            user_id=target_uuid,
            actor_id=caller_id,
            entity_id=project_uuid,
        )
    return "", 204
