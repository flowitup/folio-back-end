"""One "Trả cả tháng" (pay a whole month, C2, S3-BE-2): the idempotency record of a bulk payment.

plan §4.2. The payments themselves are ordinary labor invoices (one per worker), edited and
deleted one by one as today; this row is never shown to users (po.md §2.1: "no group record
the user can see"). It exists so that a retry after a timeout never creates a second set:
unique on (project_id, idempotency_key), a repeat of the same key returns the stored result
and writes nothing.
"""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import JSON, Column, Date, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.infrastructure.database.models.base import Base

# JSONB on PostgreSQL, generic JSON elsewhere (SQLite for tests), as invoices.items.
InvoiceIdsJSON = JSON().with_variant(JSONB(), "postgresql")


class LaborBulkPaymentBatchModel(Base):
    """A bulk month payment: which project and month, which key, which invoices it created."""

    __tablename__ = "labor_bulk_payment_batches"

    __table_args__ = (
        UniqueConstraint("project_id", "idempotency_key", name="uq_labor_bulk_payment_batches_project_key"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    project_id = Column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    # First day of the service month that was paid.
    service_month = Column(Date, nullable=False)
    # Made by the client when the confirmation opens; the same key is the same click.
    idempotency_key = Column(UUID(as_uuid=True), nullable=False)
    payment_method_id = Column(UUID(as_uuid=True), ForeignKey("payment_methods.id", ondelete="SET NULL"), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    # The labor invoices the batch created, as strings, in the order of the request.
    invoice_ids = Column(InvoiceIdsJSON, nullable=False, default=list)
    # sha256 of month|date|method|sorted(worker:amount): the same key with other content is
    # a client bug (409 idempotency_key_reused), never a replay.
    request_fingerprint = Column(String(64), nullable=False)

    def __repr__(self) -> str:
        return f"<LaborBulkPaymentBatch project={self.project_id} month={self.service_month}>"
