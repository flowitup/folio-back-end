"""Notifications API routes — user-scoped due reminders and push preferences."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from flask import Response, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from pydantic import ValidationError

from app.api._helpers.api_key_request_auth import deny_api_key_callers
from app.api._helpers.rate_limit_keys import jwt_user_key
from app.api.openapi import openapi_doc
from app.api.v1.notifications import notifications_bp
from app.api.v1.notifications.schemas import (
    NotificationPreferencesResponse,
    NotificationsQuery,
    UpdateNotificationPreferencesRequest,
)
from app.application.notes.exceptions import NoteNotFoundError
from app.infrastructure.rate_limiter import limiter
from wiring import get_container

logger = logging.getLogger(__name__)


def _err(code: int, error: str, message: str) -> tuple[Response, int]:
    return jsonify({"error": error, "message": message}), code


# ---------------------------------------------------------------------------
# GET /api/v1/notifications
# ---------------------------------------------------------------------------


@notifications_bp.get("/notifications")
@jwt_required()  # type: ignore[untyped-decorator]
@limiter.limit("120 per minute", key_func=jwt_user_key)
@openapi_doc(query=NotificationsQuery, tags=["notifications"])
def list_notifications() -> Any:
    """Lazy-compute the current user's notifications. Hard cap: 100 per kind.

    ``items`` keeps its note-only shape (existing clients index ``item.note``);
    worker-submitted attendance awaiting this user's validation ships in the
    separate ``attendance_pending`` list. ``count`` covers everything waiting:
    reminders, attendance to validate, members who joined with no project yet
    (``company_events``: both apps list them, and they are the admin's only
    sign that someone joined) and unread activity. ``events_unread`` is the
    unread activity on its own (the ``events`` page is capped at 50).
    """
    user_id = UUID(get_jwt_identity())
    container = get_container()
    if container.list_due_notifications_usecase is None:
        raise RuntimeError("list_due_notifications_usecase not wired in container")
    if container.list_pending_attendance_usecase is None:
        raise RuntimeError("list_pending_attendance_usecase not wired in container")

    try:
        dtos = container.list_due_notifications_usecase.execute(user_id=user_id)
        pending = container.list_pending_attendance_usecase.execute(user_id=user_id)
        company_events = (
            container.list_new_members_usecase.execute(admin_user_id=user_id)
            if container.list_new_members_usecase is not None
            else []
        )
    except Exception:
        logger.exception("list_notifications unexpected error user_id=%s", user_id)
        return _err(500, "InternalError", "An unexpected error occurred.")

    items = [
        {
            "kind": "note_due",
            "note": {
                "id": str(dto.note.id),
                "project_id": str(dto.note.project_id),
                "created_by": str(dto.note.created_by),
                "title": dto.note.title,
                "description": dto.note.description,
                "category": dto.note.category,
                "created_at": dto.note.created_at.isoformat(),
                "updated_at": dto.note.updated_at.isoformat(),
                "due_date": dto.due_date.isoformat() if dto.due_date else None,
                "lead_time_minutes": dto.lead_time_minutes,
            },
            "dismissed": dto.dismissed,
        }
        for dto in dtos
    ]

    attendance_pending = [
        {
            # attendance_pending = new day to validate; attendance_change = proposed edit on a validated day
            "kind": p.kind,
            "proposed_shift_type": p.proposed_shift_type,
            "proposed_supplement_hours": p.proposed_supplement_hours,
            "proposed_note": p.proposed_note,
            "entry_id": p.entry_id,
            "project_id": p.project_id,
            "project_name": p.project_name,
            "worker_id": p.worker_id,
            "worker_name": p.worker_name,
            "date": p.date,
            "shift_type": p.shift_type,
            "supplement_hours": p.supplement_hours,
            "note": p.note,
            "submitted_at": p.submitted_at,
        }
        for p in pending
    ]

    company_events_json = [
        {
            "user_id": str(event.user_id),
            "display_name": event.display_name,
            "company_id": str(event.company_id),
            "attached_at": event.attached_at.isoformat(),
        }
        for event in company_events
    ]

    locale = _feed_locale()
    events_json, events_unread = _events_feed(user_id, locale)

    response = jsonify(
        {
            "items": items,
            "attendance_pending": attendance_pending,
            "company_events": company_events_json,
            # In-app activity feed (chat, tasks, billing, membership, attendance decisions).
            "events": events_json,
            "events_unread": events_unread,
            "count": len(items) + len(attendance_pending) + len(company_events_json) + events_unread,
        }
    )
    response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response, 200


def _feed_locale() -> str:
    value = request.args.get("locale", "vi")
    return value if value in ("vi", "fr", "en") else "vi"


def _closed_scopes(repo: Any, user_id: UUID) -> tuple[list[str], list[str]]:
    """Projects and companies named by the caller's unread entries that they can no longer open
    (removed from them, or deleted): those entries would only lead to 'page not found'."""
    from types import SimpleNamespace

    from app.api.v1.projects.decorators import can_read_project

    project_ids, company_ids = repo.unread_scopes(user_id)
    closed_projects = []
    for raw in project_ids:
        try:
            if not can_read_project(SimpleNamespace(id=UUID(raw)), user_id):
                closed_projects.append(raw)
        except ValueError:
            continue
    closed_companies: list[str] = []
    access = get_container().user_company_access_repo
    if access is not None and company_ids:
        mine = {str(a.company_id) for a in access.list_for_user(user_id)}
        closed_companies = [c for c in company_ids if c not in mine]
    return closed_projects, closed_companies


def _events_feed(user_id: UUID, locale: str) -> tuple[list[dict[str, Any]], int]:
    repo = get_container().notification_event_repository
    if repo is None:
        return [], 0
    try:
        closed_projects, closed_companies = _closed_scopes(repo, user_id)
        rows = repo.list_for_user(user_id, hidden_projects=closed_projects, hidden_companies=closed_companies)
        unread = repo.unread_count(user_id, hidden_projects=closed_projects, hidden_companies=closed_companies)
    except Exception:
        # The feed is additive: a failure here must not blank the reminders and attendance.
        logger.exception("notification events failed user_id=%s", user_id)
        return [], 0
    events = []
    for row in rows:
        title, body = (row.texts.get(locale) or row.texts.get("vi") or ["", ""])[:2]
        events.append(
            {
                "id": str(row.id),
                "category": row.category,
                "kind": row.kind,
                "title": title,
                "body": body,
                "data": row.data,
                "created_at": row.created_at.isoformat(),
                "read": row.read_at is not None,
            }
        )
    return events, unread


# ---------------------------------------------------------------------------
# POST /api/v1/notifications/events/read
# ---------------------------------------------------------------------------


@notifications_bp.post("/notifications/events/read")
@jwt_required()  # type: ignore[untyped-decorator]
@deny_api_key_callers
@limiter.limit("60 per minute", key_func=jwt_user_key)
def mark_events_read() -> Any:
    """Mark the caller's activity entries read: the listed ``ids``, or all of them without a body."""
    repo = get_container().notification_event_repository
    if repo is None:
        raise RuntimeError("notification_event_repository not wired in container")
    body = request.get_json(silent=True) or {}
    raw_ids = body.get("ids") if isinstance(body, dict) else None
    ids: list[UUID] | None = None
    if raw_ids is not None:
        try:
            ids = [UUID(str(i)) for i in raw_ids][:200]
        except (ValueError, TypeError):
            return _err(400, "ValidationError", "ids must be a list of UUIDs")
    repo.mark_read(UUID(get_jwt_identity()), ids)
    return "", 204


# ---------------------------------------------------------------------------
# POST /api/v1/notifications/<uuid:note_id>/dismiss
# ---------------------------------------------------------------------------


@notifications_bp.post("/notifications/<uuid:note_id>/dismiss")
@jwt_required()  # type: ignore[untyped-decorator]
@limiter.limit("60 per minute", key_func=jwt_user_key)
def dismiss_notification(note_id: UUID) -> Any:
    """Dismiss a note notification for the current user. Idempotent."""
    actor_id = UUID(get_jwt_identity())
    container = get_container()
    if container.dismiss_notification_usecase is None:
        raise RuntimeError("dismiss_notification_usecase not wired in container")

    try:
        container.dismiss_notification_usecase.execute(
            actor_id=actor_id,
            note_id=note_id,
        )
    except NoteNotFoundError:
        # Also a note of a project the caller is not on: existence is not leaked.
        return _err(404, "NotFound", "Note not found")
    except Exception:
        logger.exception("dismiss_notification unexpected error note_id=%s", note_id)
        return _err(500, "InternalError", "An unexpected error occurred.")

    return "", 204


# ---------------------------------------------------------------------------
# GET / PUT /api/v1/notifications/preferences
# ---------------------------------------------------------------------------


def _preferences_repo() -> Any:
    repo = get_container().notification_preference_repository
    if repo is None:
        raise RuntimeError("notification_preference_repository not wired in container")
    return repo


@notifications_bp.get("/notifications/preferences")
@openapi_doc(
    summary="Read the caller's push notification preferences",
    responses={200: NotificationPreferencesResponse},
    tags=["notifications"],
)
@jwt_required()  # type: ignore[untyped-decorator]
@limiter.limit("60 per minute", key_func=jwt_user_key)
def get_notification_preferences() -> Any:
    """All-on is the default, so a user who never changed anything still gets a full body."""
    return jsonify(_preferences_repo().get(UUID(get_jwt_identity())))


@notifications_bp.put("/notifications/preferences")
@openapi_doc(
    summary="Update the caller's push notification preferences (partial)",
    request=UpdateNotificationPreferencesRequest,
    responses={200: NotificationPreferencesResponse},
    tags=["notifications"],
)
@jwt_required()  # type: ignore[untyped-decorator]
@deny_api_key_callers
@limiter.limit("30 per minute", key_func=jwt_user_key)
def update_notification_preferences() -> Any:
    """Partial update: omitted fields keep their value, unknown fields are a 422."""
    try:
        body = UpdateNotificationPreferencesRequest.model_validate(request.get_json(silent=True) or {})
    except ValidationError as exc:
        return _err(422, "ValidationError", exc.errors()[0].get("msg", "invalid body"))

    changes = body.model_dump(exclude_none=True)
    user_id = UUID(get_jwt_identity())
    if not changes:
        return jsonify(_preferences_repo().get(user_id))
    return jsonify(_preferences_repo().update(user_id, changes))
