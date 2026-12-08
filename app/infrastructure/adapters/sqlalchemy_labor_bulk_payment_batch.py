"""The idempotency record of "Trả cả tháng" (S3-BE-2): read by key, added inside the caller's transaction."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import List, Optional
from uuid import UUID, uuid4

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.application.labor.pay_month_usecase import StoredBatch
from app.infrastructure.database.models.labor_bulk_payment_batch import LaborBulkPaymentBatchModel


def project_lock_statement(project_id: UUID) -> Select:
    """SELECT projects.id ... FOR NO KEY UPDATE (key_share=True); SQLite renders no lock."""
    from app.infrastructure.database.models.project import ProjectModel

    return select(ProjectModel.id).where(ProjectModel.id == project_id).with_for_update(key_share=True)


def _to_stored(m: LaborBulkPaymentBatchModel) -> StoredBatch:
    return StoredBatch(
        id=m.id,
        project_id=m.project_id,
        service_month=m.service_month,
        idempotency_key=m.idempotency_key,
        payment_method_id=m.payment_method_id,
        created_by=m.created_by,
        created_at=m.created_at,
        invoice_ids=[UUID(str(i)) for i in (m.invoice_ids or [])],
        request_fingerprint=m.request_fingerprint,
    )


class SQLAlchemyLaborBulkPaymentBatchRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def lock_project(self, project_id: UUID) -> bool:
        """Lock the project row until the transaction ends (FOR NO KEY UPDATE; ignored by SQLite).

        Two "Trả cả tháng" on the same site queue here: the second recomputes the balances
        after the first committed, so it finds its key (replay) or nobody owed.
        ``key_share=True`` gives FOR NO KEY UPDATE: unlike a plain FOR UPDATE it does not
        conflict with the FOR KEY SHARE every invoice insert takes on its project, so a
        single payment holding the payment-method lock cannot deadlock with it (TL, 13:34Z).
        """
        row = self._session.execute(project_lock_statement(project_id)).first()
        return row is not None

    def find(self, project_id: UUID, idempotency_key: UUID) -> Optional[StoredBatch]:
        m = (
            self._session.query(LaborBulkPaymentBatchModel)
            .filter_by(project_id=project_id, idempotency_key=idempotency_key)
            .populate_existing()
            .first()
        )
        return _to_stored(m) if m else None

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
    ) -> StoredBatch:
        """Stage the record in the open transaction (flush, no commit): it commits with the rows."""
        m = LaborBulkPaymentBatchModel(
            id=uuid4(),
            project_id=project_id,
            service_month=service_month,
            idempotency_key=idempotency_key,
            payment_method_id=payment_method_id,
            created_by=created_by,
            created_at=datetime.now(timezone.utc),
            invoice_ids=[str(i) for i in invoice_ids],
            request_fingerprint=request_fingerprint,
        )
        self._session.add(m)
        self._session.flush()
        return _to_stored(m)
