"""Materials & services expenses API routes.

Endpoints (2):
  GET  /billing/materials-expenses                    → list (jwt, refundable filter)
  PATCH /billing/materials-expenses/<invoice_id>      → set refundable_status (jwt, 30/min)

Company-admin gate mirrors billing-documents authz.
Decorator order: @jwt_required() BEFORE @limiter.limit(...).
"""

from __future__ import annotations

import dataclasses
from typing import Optional, Tuple
from uuid import UUID

from flask import Response, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from pydantic import BaseModel, ValidationError, field_validator

from app.api._helpers.pydantic_errors import validation_message
from app.api._helpers.pagination import parse_limit_offset
from app.api._helpers.rate_limit_keys import jwt_user_key
from app.api.v1.ops_context import is_platform_ops
from app.api.v1.billing import billing_documents_bp
from app.domain.billing.exceptions import ForbiddenCompanyBillingError
from app.domain.entities.invoice import RefundableStatus, RefundedBy
from app.domain.exceptions.invoice_exceptions import (
    InvalidInvoiceDataError,
    InvoiceNotFoundError,
    InvoiceNumberConflictError,
)
from app.infrastructure.rate_limiter import limiter
from wiring import get_container


def _err(error: str, message: str, status: int) -> Tuple[Response, int]:
    return jsonify({"error": error, "message": message}), status


# ---------------------------------------------------------------------------
# Pydantic schema for PATCH body
# ---------------------------------------------------------------------------


class SetRefundableStatusSchema(BaseModel):
    """Body for PATCH /billing/materials-expenses/<invoice_id>.

    refundable_status=null clears the field (moves to not-refundable).
    refunded_by ('company' | 'bank') is only meaningful when refundable_status ==
    'refunded'; the use-case silently forces it to NULL for any other status.
    """

    refundable_status: Optional[str] = None
    refunded_by: Optional[str] = None

    @field_validator("refundable_status")
    @classmethod
    def validate_status(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        valid = {s.value for s in RefundableStatus}
        if v not in valid:
            raise ValueError(f"Invalid refundable_status {v!r}. Allowed: {sorted(valid)}")
        return v

    @field_validator("refunded_by")
    @classmethod
    def validate_refunded_by(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        valid = {b.value for b in RefundedBy}
        if v not in valid:
            raise ValueError(f"Invalid refunded_by {v!r}. Allowed: {sorted(valid)}")
        return v


# ---------------------------------------------------------------------------
# GET /billing/materials-expenses
# ---------------------------------------------------------------------------


@billing_documents_bp.route("/billing/materials-expenses", methods=["GET"])
@jwt_required()
@limiter.limit("60 per minute", key_func=jwt_user_key)
def list_materials_expenses():
    """List materials & services invoices accessible to the caller.

    Query params:
      refundable  : true | false (default: true)
      company_id  : optional UUID — restrict to one company
      limit       : int (default 50, max 200)
      offset      : int (default 0)
      status      : optional refundable_status filter (refundable | refund_pending | refunded)
      q           : optional search (invoice number, recipient or project name;
                    case-insensitive substring, first 100 characters)
      channel     : optional 'company' | 'bank' — what that refund channel still owes
      project_id  : optional UUID — one project (also narrows the summary)

    Response: { items: [...], total, limit, offset, summary }
    summary is { refundable_amount, refunded_total, refunded_by_company, refunded_by_bank,
    refunded_by_both, bank_outstanding, refundable_count, bank_outstanding_count,
    refunded_by_company_count, refunded_by_bank_count, flagged_total, flagged_count }
    (gate C7: the counts of the rows behind the four lane figures, and every tracked
    expense once: per lane, waiting + done = flagged)
    (aggregated over the full filter set, not just the page, and regardless of q)
    when refundable=true, else null.
    """
    # Parse refundable param — default True
    refundable_str = request.args.get("refundable", "true").strip().lower()
    if refundable_str == "true":
        refundable: Optional[bool] = True
    elif refundable_str == "false":
        refundable = False
    else:
        return _err("ValidationError", "refundable must be 'true' or 'false'", 400)

    company_id: Optional[UUID] = None
    company_id_str = request.args.get("company_id")
    if company_id_str:
        try:
            company_id = UUID(company_id_str)
        except ValueError:
            return _err("ValidationError", "Invalid company_id", 400)

    try:
        limit, offset = parse_limit_offset(request.args)
    except ValueError as exc:
        return _err("ValidationError", str(exc), 400)

    # Drill-down filters (dashboard refund pills, summary cards): which channel still owes
    # the expense, and one project. The summary follows project_id, not channel.
    channel = request.args.get("channel") or None
    if channel not in (None, "company", "bank"):
        return _err("ValidationError", "channel must be 'company' or 'bank'", 400)
    project_id: Optional[UUID] = None
    project_id_str = request.args.get("project_id")
    if project_id_str:
        try:
            project_id = UUID(project_id_str)
        except ValueError:
            return _err("ValidationError", "Invalid project_id", 400)
    # Optional filter for the refundable list: one refund status.
    status_filter = (request.args.get("status") or "").strip() or None
    if status_filter is not None and status_filter not in {st.value for st in RefundableStatus}:
        return _err("ValidationError", "Invalid status", 400)

    user_id = UUID(get_jwt_identity())
    is_superadmin = is_platform_ops()

    try:
        result = get_container().list_materials_expenses_usecase.execute(
            user_id=user_id,
            is_superadmin=is_superadmin,
            company_id=company_id,
            refundable=refundable,
            limit=limit,
            offset=offset,
            search=(request.args.get("q") or "")[:100],
            channel=channel,
            refundable_status=status_filter,
            project_id=project_id,
        )
    except ForbiddenCompanyBillingError:
        return _err("Forbidden", "You do not have admin access to the requested company", 403)

    return jsonify(
        {
            "items": [dataclasses.asdict(item) for item in result.items],
            "total": result.total,
            "limit": result.limit,
            "offset": result.offset,
            "summary": dataclasses.asdict(result.summary) if result.summary is not None else None,
        }
    )


# ---------------------------------------------------------------------------
# PATCH /billing/materials-expenses/<invoice_id>
# ---------------------------------------------------------------------------


@billing_documents_bp.route("/billing/materials-expenses/<invoice_id>", methods=["PATCH"])
@jwt_required()
@limiter.limit("120 per minute", key_func=jwt_user_key)
def set_materials_expense_refundable_status(invoice_id: str):
    """Set or clear the refundable_status on a materials_services invoice.

    Body: {
      "refundable_status": "refundable" | "refund_pending" | "refunded" | null,
      "refunded_by": "company" | "bank" | null
    }
    refunded_by is only meaningful when refundable_status == "refunded": any other
    status forces it to NULL server-side. Omitted/null with "refunded" defaults to
    "company".

    Error mapping:
      400 — invalid invoice_id UUID, wrong invoice type, invalid status value
      403 — caller is not company-admin for the invoice's project company
      404 — invoice not found
      409 — concurrent request claimed the same auto-generated release number;
            retried internally, returned only if every retry conflicted
    """
    try:
        invoice_uuid = UUID(invoice_id)
    except ValueError:
        return _err("ValidationError", f"Invalid invoice_id: {invoice_id!r}", 400)

    raw_body = request.get_json(force=True, silent=True) or {}

    # Pydantic validates the status value
    try:
        body = SetRefundableStatusSchema.model_validate(raw_body)
    except ValidationError as exc:
        return _err("ValidationError", validation_message(exc), 400)

    user_id = UUID(get_jwt_identity())
    is_superadmin = is_platform_ops()

    try:
        updated = get_container().set_refundable_status_usecase.execute(
            user_id=user_id,
            is_superadmin=is_superadmin,
            invoice_id=invoice_uuid,
            refundable_status=body.refundable_status,
            refunded_by=body.refunded_by,
        )
    except InvoiceNotFoundError:
        return _err("NotFound", f"Invoice {invoice_id} not found", 404)
    except InvalidInvoiceDataError as exc:
        return _err("ValidationError", str(exc), 400)
    except ForbiddenCompanyBillingError:
        return _err("Forbidden", "You do not have admin access to this invoice's company", 403)
    except InvoiceNumberConflictError:
        return _err("Conflict", "Concurrent request generated the same invoice number, please retry", 409)

    notifier = get_container().billing_push_notifier
    if notifier is not None and body.refundable_status in ("refund_pending", "refunded"):
        notifier.refund_status_changed(
            status=body.refundable_status,
            payer_id=UUID(updated.created_by),
            actor_id=user_id,
            project_id=UUID(updated.project_id),
            invoice_id=invoice_uuid,
        )
    return jsonify(dataclasses.asdict(updated))
