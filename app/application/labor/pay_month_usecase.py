"""Pay a whole month on one site ("Trả cả tháng", owner card C2 = A, S3-BE-2).

plan §4.2 [replan 11:40], po.md §2.1, Tech Lead decision ``dev/tl-be2-decision.md`` (13:34Z).
One confirmation pays every worker the user kept ticked, each exactly what that worker is owed
for THAT month on THAT site. Still one ordinary labor payment (invoice of type ``labor``) per
worker, built by ``CreateInvoiceUseCase.prepare`` (the single payment's checks and number), all
written by one ``add_all`` flush and committed ONCE. Any error is one rollback: no row, no
number, no batch record.

Order inside the one transaction (TL §2):

b. lock the project row (FOR NO KEY UPDATE; a no-op on SQLite), so two clicks queue;
c. the key is stored: same fingerprint → the stored result (replay), other → ``idempotency_key_reused``;
d. fresh balances for the month (the C4 reader) checked against the confirmed lines
   (``check_month_preview``): ``nothing_to_pay`` / ``stale_preview`` with the fresh list;
e. ``prepare()`` per kept worker, in the order of the request, at the fresh balance;
f. ``add_all`` (one flush);
g. post-check: every paid worker's balance for the month is now exactly 0.00, else ``stale_preview``;
h. the batch row (a unique violation, only possible where the lock is ignored, is a replay);
i. one commit.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Callable, Dict, List, Optional, Protocol, Sequence
from uuid import UUID

from app.application.invoice.create_invoice import CreateInvoiceRequest, CreateInvoiceUseCase
from app.application.invoice.dtos import InvoiceResponse
from app.application.invoice.ports import IInvoiceRepository
from app.application.labor.owed_workers_usecase import GetOwedWorkersRequest, GetOwedWorkersUseCase, OwedWorker
from app.domain.entities.invoice import Invoice, InvoiceType
from app.domain.labor.month_payment import CENT, ExpectedPayment, MonthPreviewVerdict, check_month_preview

logger = logging.getLogger(__name__)

ZERO = Decimal("0")


@dataclass(frozen=True)
class StoredBatch:
    """A stored "Trả cả tháng": what a replay of the same key answers."""

    id: UUID
    project_id: UUID
    service_month: date
    idempotency_key: UUID
    payment_method_id: Optional[UUID]
    created_by: Optional[UUID]
    created_at: datetime
    invoice_ids: List[UUID] = field(default_factory=list)
    request_fingerprint: str = ""


class BatchRepositoryPort(Protocol):
    def lock_project(self, project_id: UUID) -> bool: ...

    def find(self, project_id: UUID, idempotency_key: UUID) -> Optional[StoredBatch]: ...

    def add(
        self,
        *,
        project_id: UUID,
        service_month: date,
        idempotency_key: UUID,
        payment_method_id: Optional[UUID],
        created_by: Optional[UUID],
        invoice_ids: List[UUID],
        request_fingerprint: str,
    ) -> StoredBatch: ...


class TransactionalSessionPort(Protocol):
    def commit(self) -> None: ...

    def rollback(self) -> None: ...


class NothingToPayError(Exception):
    """Nobody is owed for that month on that site any more (409 ``nothing_to_pay``)."""


class StalePreviewError(Exception):
    """A kept worker is no longer owed, or owed another amount (409 ``stale_preview``)."""

    def __init__(self, fresh: List[OwedWorker]) -> None:
        super().__init__("The confirmed list no longer matches what is owed")
        self.fresh = fresh


class IdempotencyKeyReusedError(Exception):
    """The same key with other content (409 ``idempotency_key_reused``): a client bug."""


class ProjectNotFoundForPaymentError(Exception):
    """The project row is gone (404)."""


@dataclass(frozen=True)
class PayMonthLine:
    worker_id: UUID
    amount: Decimal
    # The line text the platform's single dialog writes; blank → the worker's name.
    description: Optional[str] = None


@dataclass(frozen=True)
class PayMonthRequest:
    project_id: UUID
    created_by: UUID
    company_id: Optional[UUID]
    service_month: date  # any day of the month; the first is used
    issue_date: date
    payment_method_id: Optional[UUID]
    idempotency_key: UUID
    expected: Sequence[PayMonthLine]


@dataclass(frozen=True)
class PayMonthResult:
    batch_id: UUID
    service_month: date
    invoices: List[InvoiceResponse]
    replayed: bool

    @property
    def count(self) -> int:
        return len(self.invoices)

    @property
    def total(self) -> Decimal:
        return sum((Decimal(str(i.total_amount)) for i in self.invoices), ZERO).quantize(CENT)


def request_fingerprint(request: PayMonthRequest) -> str:
    """sha256 of month|date|method|sorted(worker:amount); the descriptions are not part of it."""
    lines = sorted(f"{line.worker_id}:{line.amount.quantize(CENT)}" for line in request.expected)
    raw = "|".join(
        [
            request.service_month.replace(day=1).isoformat(),
            request.issue_date.isoformat(),
            str(request.payment_method_id or ""),
            ",".join(lines),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class PayMonthUseCase:
    def __init__(
        self,
        invoice_repo: IInvoiceRepository,
        create_invoice_usecase: CreateInvoiceUseCase,
        get_owed_workers_usecase: GetOwedWorkersUseCase,
        batches: BatchRepositoryPort,
        db_session: TransactionalSessionPort,
        is_unique_violation: Callable[[BaseException], bool] = lambda e: False,
    ) -> None:
        self._invoices = invoice_repo
        self._create = create_invoice_usecase
        self._owed = get_owed_workers_usecase
        self._batches = batches
        self._db = db_session
        self._is_unique_violation = is_unique_violation

    def execute(self, request: PayMonthRequest) -> PayMonthResult:
        month = request.service_month.replace(day=1)
        fingerprint = request_fingerprint(request)
        try:
            # b. Two posts on the same site queue here.
            if not self._batches.lock_project(request.project_id):
                raise ProjectNotFoundForPaymentError(str(request.project_id))

            # c. The same click again: answer what was stored, write nothing.
            stored = self._batches.find(request.project_id, request.idempotency_key)
            if stored is not None:
                result = self._replay(stored, fingerprint)
                self._db.rollback()  # nothing written; ends the transaction and the lock
                return result

            # d. Fresh balances, compared with what the user confirmed.
            fresh = self._fresh(request.project_id, month)
            balances = {w.worker_id: w.owed for w in fresh}
            verdict = check_month_preview(
                [ExpectedPayment(worker_id=line.worker_id, amount=line.amount) for line in request.expected],
                balances,
            )
            if verdict is MonthPreviewVerdict.NOTHING_TO_PAY:
                raise NothingToPayError()
            if verdict is MonthPreviewVerdict.STALE_PREVIEW:
                raise StalePreviewError(fresh)

            # e. One prepared labor invoice per kept worker, at the fresh balance.
            names = {w.worker_id: w.name for w in fresh}
            prepared = [
                self._prepare_line(request, line, month, balances[line.worker_id], names[line.worker_id])
                for line in request.expected
            ]

            # f. One flush for every row.
            saved = self._invoices.add_all(prepared)

            # g. Post-check: the month of every paid worker now balances exactly (earned − paid
            # = 0.00). Not ``owed``, which stops at 0: a payment that landed between d and e
            # leaves the month overpaid, and that must refuse the batch too.
            after = self._month_balances(request.project_id, month)
            if any(after.get(line.worker_id) != ZERO for line in request.expected):
                # Roll back first: the fresh list sent back must not count this batch's rows.
                self._db.rollback()
                raise StalePreviewError(self._fresh(request.project_id, month))

            # h. The idempotency record, in the same transaction.
            try:
                batch = self._batches.add(
                    project_id=request.project_id,
                    service_month=month,
                    idempotency_key=request.idempotency_key,
                    payment_method_id=request.payment_method_id,
                    created_by=request.created_by,
                    invoice_ids=[inv.id for inv in saved],
                    request_fingerprint=fingerprint,
                )
            except Exception as exc:
                if not self._is_unique_violation(exc):
                    raise
                # Only where the lock is ignored (SQLite): another post with this key won.
                self._db.rollback()
                stored = self._batches.find(request.project_id, request.idempotency_key)
                if stored is None:
                    raise
                result = self._replay(stored, fingerprint)
                self._db.rollback()
                return result

            # i. Once.
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise

        rows = [InvoiceResponse.from_entity(inv) for inv in saved]
        result = PayMonthResult(batch_id=batch.id, service_month=month, invoices=rows, replayed=False)
        logger.info(
            "labor.bulk_payment project=%s month=%s count=%d total=%s batch=%s user=%s",
            request.project_id,
            month.strftime("%Y-%m"),
            result.count,
            result.total,
            batch.id,
            request.created_by,
        )
        return result

    def _prepare_line(
        self, request: PayMonthRequest, line: PayMonthLine, month: date, balance: Decimal, name: str
    ) -> Invoice:
        """The labor invoice of one worker, checked and numbered by CreateInvoiceUseCase.prepare().

        Without a line text from the client, the line says the payee's name as prepare() resolved
        it from the worker row, so the line and the payee can never differ.
        """
        text = (line.description or "").strip()
        invoice = self._create.prepare(
            CreateInvoiceRequest(
                project_id=request.project_id,
                created_by=request.created_by,
                type=InvoiceType.LABOR,
                issue_date=request.issue_date,
                recipient_name=name,
                items=[
                    {
                        "description": text or name,
                        "quantity": 1,
                        "unit_price": str(balance.quantize(CENT)),
                        "vat_rate": 0,
                    }
                ],
                payment_method_id=request.payment_method_id,
                company_id=request.company_id,
                service_month=month,
                worker_id=line.worker_id,
            )
        )
        if not text and invoice.recipient_name and invoice.items[0].description != invoice.recipient_name:
            invoice.items = [replace(invoice.items[0], description=invoice.recipient_name)]
        return invoice

    def _fresh(self, project_id: UUID, month: date) -> List[OwedWorker]:
        return self._owed.execute(GetOwedWorkersRequest(project_id=project_id, month=month)).workers

    def _month_balances(self, project_id: UUID, month: date) -> Dict[UUID, Decimal]:
        """Earned − paid for that month, per worker of the site, overpaid months included."""
        result = self._owed.execute(GetOwedWorkersRequest(project_id=project_id, month=month, include_settled=True))
        return {w.worker_id: sum((m.remaining for m in w.months), ZERO).quantize(CENT) for w in result.workers}

    def _replay(self, stored: StoredBatch, fingerprint: str) -> PayMonthResult:
        """The stored batch: the rows of ``invoice_ids`` that still exist, as they are now."""
        if stored.request_fingerprint != fingerprint:
            raise IdempotencyKeyReusedError()
        rows: List[InvoiceResponse] = []
        by_id: Dict[UUID, InvoiceResponse] = {}
        for invoice_id in stored.invoice_ids:
            invoice = self._invoices.find_by_id(invoice_id)
            if invoice is not None:
                by_id[invoice_id] = InvoiceResponse.from_entity(invoice)
                rows.append(by_id[invoice_id])
        return PayMonthResult(batch_id=stored.id, service_month=stored.service_month, invoices=rows, replayed=True)
