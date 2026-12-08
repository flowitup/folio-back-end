"""Add labor_bulk_payment_batches: the idempotency record of "Trả cả tháng" (S3-BE-2, C2).

plan §4.2. One row per bulk month payment: project, service month, the client's idempotency
key, the method, who and when, and the ids of the labor invoices it created. Unique on
(project_id, idempotency_key): a retry with the same key returns the stored result and
writes nothing. Never shown to users; the payments are ordinary labor invoices.

A new table only: the master API on the same database never names it.

Revision ID: f9c2c6b6dc71
Revises: 953dc0d5cc9b
Create Date: 2026-12-08 12:50:00.000000
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "f9c2c6b6dc71"
down_revision = "953dc0d5cc9b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "labor_bulk_payment_batches",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("service_month", sa.Date(), nullable=False),
        sa.Column("idempotency_key", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_method_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("invoice_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["payment_method_id"], ["payment_methods.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "idempotency_key", name="uq_labor_bulk_payment_batches_project_key"),
    )


def downgrade() -> None:
    op.drop_table("labor_bulk_payment_batches")
