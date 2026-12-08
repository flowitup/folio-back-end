"""The tick "Ngân hàng đã hoàn cho khách" on a client payment (S3-BE-6, owner card A, 2026-12-08).

  PATCH /projects/<project_id>/invoices/<invoice_id>/bank-refunded-client
        body {"refunded": true | false} -> 200, the invoice as the detail route answers it

Ticked, a client payment (the automatic release of a paid facture) counts against the
bank credit: "Chưa giải ngân" = budget − manual releases − bank-refund releases − ticked
client payments. Who may tick: ``project:manage_invoices`` AND ``project:view_budget``,
the pair that may record a "Giải ngân" today. No bell, no push, no closed-month entry.
Kept out of invoice_routes.py on purpose (that file is shared with other packages).
"""

from __future__ import annotations

from uuid import UUID

from flask import jsonify, request
from flask.typing import ResponseReturnValue
from flask_jwt_extended import get_jwt, jwt_required
from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError

from app.api._helpers.rate_limit_keys import jwt_user_key
from app.api._helpers.validation_error import validation_error_response
from app.api.openapi import openapi_doc
from app.api.v1.invoices import invoice_bp
from app.api.v1.invoices.invoice_routes import _error_response, invoice_detail_body
from app.api.v1.projects.budget_scope import budget_forbidden, caller_sees_budget
from app.api.v1.projects.decorators import require_permission, require_project_access
from app.domain.exceptions.invoice_exceptions import InvoiceNotFoundError, NotAClientPaymentError
from app.infrastructure.rate_limiter import limiter
from wiring import get_container


class BankRefundedClientSchema(BaseModel):
    """``refunded``: true ticks, false unticks. A JSON boolean, nothing else."""

    model_config = ConfigDict(extra="forbid")

    refunded: StrictBool


@invoice_bp.route("/projects/<project_id>/invoices/<invoice_id>/bank-refunded-client", methods=["PATCH"])
@openapi_doc(
    summary="Tick or untick 'Ngân hàng đã hoàn cho khách' on a client payment",
    request=BankRefundedClientSchema,
    tags=["invoices"],
)
@jwt_required()
@limiter.limit("30 per minute", key_func=jwt_user_key)
@require_permission("project:manage_invoices")
@require_project_access(write=True, permission="project:manage_invoices")
def set_bank_refunded_client(project_id: str, invoice_id: str) -> ResponseReturnValue:
    """Set or clear the tick; idempotent (a second tick keeps the first time and user)."""
    # The financing side: without the budget the caller sees neither the figure nor
    # these rows, so they cannot tick (same 403 as recording a release).
    if not caller_sees_budget(project_id):
        return budget_forbidden()
    try:
        data = BankRefundedClientSchema.model_validate(request.get_json(silent=True) or {})
    except ValidationError as e:
        return validation_error_response(e, status_code=400)
    try:
        invoice_uuid = UUID(invoice_id)
    except ValueError:
        return _error_response("NotFound", f"Invoice {invoice_id} not found", 404)

    try:
        result = get_container().set_bank_refunded_client_usecase.execute(
            project_id=UUID(project_id),
            invoice_id=invoice_uuid,
            user_id=UUID(get_jwt()["sub"]),
            refunded=data.refunded,
        )
    except InvoiceNotFoundError:
        return _error_response("NotFound", f"Invoice {invoice_id} not found", 404)
    except NotAClientPaymentError as e:
        return _error_response("not_a_client_payment", str(e), 400)
    return jsonify(invoice_detail_body(project_id, result))
