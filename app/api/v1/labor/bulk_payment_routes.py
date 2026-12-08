"""Pay a whole month on one site ("Trả cả tháng", owner card C2 = A, S3-BE-2).

POST /projects/<project_id>/labor-payments/bulk
    {"service_month": "2026-11-01", "issue_date": "2026-12-08", "payment_method_id": "uuid or null",
     "idempotency_key": "uuid made by the client when the confirmation opens",
     "expected": [{"worker_id": "...", "amount": "1200.00"}]}
    → 201 {"batch_id", "service_month", "count", "total", "invoices": [created invoices]}
           (+ "month_closed": true, "closed_months" when the month is closed, as a single payment)
    → 200 the stored result, for a repeat of the same idempotency_key (nothing written)
    → 409 {"error": "stale_preview", "workers": [fresh lines], "total_owed"}: a kept worker is no
           longer owed, or owed another amount, or nobody was kept; nothing written
    → 409 {"error": "nothing_to_pay"}: nobody is owed for that month any more; nothing written
    → 400 a malformed body or a worker listed twice; 404/409/403 a payment method that is unknown,
           inactive or of another company (as a single payment)

The preview is ``GET /projects/<project_id>/labor-owed-workers?month=YYYY-MM``. ``expected`` may be
a subset of it (the user unticked workers): only the listed workers are paid, each exactly their
fresh balance for that month; the others are not compared and stay owed. One ordinary labor
payment per worker, in one transaction: all or nothing. Bell: ``invoice_created`` per row.

Rights: exactly those of a single payment (``project:manage_invoices``, write access to the
project). 5 calls a minute.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from flask import jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.api._helpers.validation_error import validation_error_response
from app.api.openapi import openapi_doc
from app.api.v1._company_activity import notify_admins
from app.api.v1.labor import labor_bp
from app.api.v1.labor._labor_validation_error_helper import _error_response
from app.api.v1.labor.month_closure_audit import record_closed_month_writes, touch
from app.api.v1.labor.owed_routes import OwedWorkerResponse, _money, _worker_response
from app.api.v1.projects.decorators import require_permission, require_project_access
from app.application.labor.pay_month_usecase import (
    IdempotencyKeyReusedError,
    NothingToPayError,
    PayMonthLine,
    PayMonthRequest,
    ProjectNotFoundForPaymentError,
    StalePreviewError,
)
from app.domain.companies.exceptions import ForbiddenCompanyError
from app.domain.exceptions.invoice_exceptions import (
    InvalidInvoiceDataError,
    InvoiceNumberConflictError,
    WorkerNotInProjectError,
)
from app.domain.labor.month_payment import DuplicateWorkerInPreviewError
from app.domain.payment_methods.exceptions import PaymentMethodNotActiveError, PaymentMethodNotFoundError
from app.infrastructure.rate_limiter import limiter
from wiring import get_container

# A site has about 60 workers; anything far beyond is not a confirmation a person read (TL: 200).
_MAX_LINES = 200


class PayMonthLineSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    worker_id: UUID
    # The preview's "owed" string, untouched; compared on the cent, never rounded to match.
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    # The line text the platform's single dialog writes; absent or blank → the worker's name.
    description: Optional[str] = Field(None, max_length=500)


class PayMonthSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service_month: date = Field(description='The month paid: "YYYY-MM-01" (or "YYYY-MM").')
    issue_date: date = Field(description="One payment date for every row.")
    payment_method_id: Optional[UUID] = None
    idempotency_key: UUID = Field(description="Made by the client when the confirmation opens.")
    expected: List[PayMonthLineSchema] = Field(max_length=_MAX_LINES)

    @field_validator("service_month", mode="before")
    @classmethod
    def month_only(cls, v):
        if isinstance(v, str) and len(v) == 7:
            return f"{v}-01"
        return v


class PayMonthResponse(BaseModel):
    batch_id: str
    service_month: str
    count: int
    total: str
    invoices: List[dict]
    replayed: Optional[bool] = None
    month_closed: Optional[bool] = None
    closed_months: Optional[List[str]] = None


class StalePreviewResponse(BaseModel):
    error: str
    message: str
    workers: List[OwedWorkerResponse]
    total_owed: str


def _owed_conflict(error: str, message: str, fresh: list):
    """409 with the fresh preview of the month (the labor-owed-workers lines), nothing written."""
    return (
        jsonify(
            StalePreviewResponse(
                error=error,
                message=message,
                workers=[_worker_response(w) for w in fresh],
                total_owed=_money(sum((w.owed for w in fresh), Decimal("0"))),
            ).model_dump()
        ),
        409,
    )


def _invoice_dict(inv, company_pm: set, personal_pm: set) -> dict:
    """The shape the single create route answers (same enrichments)."""
    from app.api.v1.invoices import invoice_routes as ir

    d = dataclasses.asdict(inv)
    ir._enrich_invoice_with_company_payment(d, inv.payment_method_id, company_pm)
    ir._enrich_invoice_with_personal_payment(d, inv.payment_method_id, personal_pm)
    ir._enrich_refunds_invoice_number(d, inv.refunds_invoice_id)
    ir._enrich_applied_to_invoice_number(d, inv.applied_to_invoice_id)
    ir._enrich_paid_with_returns(d, inv.id)
    ir._enrich_has_bank_refund(d, inv.id, inv.type)
    return d


def _result_body(result, project_uuid: UUID) -> dict:
    from app.api.v1.invoices import invoice_routes as ir

    company_pm = {str(u) for u in ir._get_company_payment_method_ids(project_uuid)}
    personal_pm = {str(u) for u in ir._get_personal_payment_method_ids(project_uuid)}
    return {
        "batch_id": str(result.batch_id),
        "service_month": result.service_month.isoformat(),
        "count": result.count,
        "total": _money(result.total),
        "invoices": [_invoice_dict(inv, company_pm, personal_pm) for inv in result.invoices],
    }


@labor_bp.route("/projects/<project_id>/labor-payments/bulk", methods=["POST"])
@openapi_doc(
    summary='Pay a whole month on the site ("Trả cả tháng"): one labor payment per kept worker, all or nothing',
    request=PayMonthSchema,
    responses={201: PayMonthResponse, 200: PayMonthResponse, 409: StalePreviewResponse},
    tags=["labor"],
)
@jwt_required()
@limiter.limit("5 per minute")
@require_permission("project:manage_invoices")
@require_project_access(write=True, permission="project:manage_invoices")
def pay_month(project_id: str):
    try:
        data = PayMonthSchema.model_validate(request.get_json(silent=True) or {})
    except ValidationError as e:
        return validation_error_response(e, status_code=400)

    project_uuid = UUID(project_id)
    from app.api.v1.invoices.invoice_routes import _get_project_company_id

    try:
        result = get_container().pay_month_usecase.execute(
            PayMonthRequest(
                project_id=project_uuid,
                created_by=UUID(str(get_jwt_identity())),
                company_id=_get_project_company_id(project_uuid),
                service_month=data.service_month,
                issue_date=data.issue_date,
                payment_method_id=data.payment_method_id,
                idempotency_key=data.idempotency_key,
                expected=[
                    PayMonthLine(worker_id=line.worker_id, amount=line.amount, description=line.description)
                    for line in data.expected
                ],
            )
        )
    except DuplicateWorkerInPreviewError as e:
        return _error_response("ValidationError", str(e), 400)
    except NothingToPayError:
        return _owed_conflict("nothing_to_pay", "Nobody is owed for this month any more", [])
    except StalePreviewError as e:
        return _owed_conflict("stale_preview", "The amounts owed changed; review the list again", e.fresh)
    except IdempotencyKeyReusedError:
        return _error_response(
            "idempotency_key_reused", "This idempotency_key was already used for another payment", 409
        )
    except ProjectNotFoundForPaymentError:
        return _error_response("NotFound", "Project not found", 404)
    except InvoiceNumberConflictError:
        return _error_response("Conflict", "Invoice number conflict, please retry", 409)
    except PaymentMethodNotFoundError:
        return _error_response("NotFound", "Payment method not found", 404)
    except PaymentMethodNotActiveError:
        return _error_response("Conflict", "Payment method is inactive and cannot be used", 409)
    except ForbiddenCompanyError:
        return _error_response("Forbidden", "Payment method belongs to a different company", 403)
    except WorkerNotInProjectError:
        return _error_response("worker_not_in_project", "Worker does not belong to this project", 400)
    except InvalidInvoiceDataError as e:
        return _error_response("ValidationError", str(e), 400)

    body = _result_body(result, project_uuid)
    if result.replayed:
        body["replayed"] = True
        return jsonify(body), 200

    # After the commit, as a single payment does (never able to fail the request): one bell
    # line per row; one push per recipient per batch (the first row pushes, rows 2..N do not).
    from app.api.v1.invoices.invoice_routes import _invoice_activity, _invoice_subject

    for index, inv in enumerate(result.invoices):
        notify_admins(
            "invoice_created",
            _invoice_subject(inv),
            project_id=project_id,
            push=index == 0,
            **_invoice_activity(inv),
        )
    closed = record_closed_month_writes(
        project_id,
        [touch(inv.service_month, "payment_created", inv.id, inv.worker_id, dated=False) for inv in result.invoices],
    )
    if closed:
        body["month_closed"] = True
        body["closed_months"] = closed
    return jsonify(body), 201
