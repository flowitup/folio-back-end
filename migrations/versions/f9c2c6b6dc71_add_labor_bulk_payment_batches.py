"""Add labor_bulk_payment_batches and companies.default_payment_method_id (S3-BE-2, C2).

plan §4.2. One row per bulk month payment ("Trả cả tháng"): project, service month, the
client's idempotency key, the method, who and when, and the ids of the labor invoices it
created. Unique on (project_id, idempotency_key): a retry with the same key returns the
stored result and writes nothing. Never shown to users; the payments are ordinary labor
invoices.

companies.default_payment_method_id: the method preselected when wages are paid (po.md
§2.2), nullable, foreign key to payment_methods ON DELETE SET NULL. No backfill: null means
nothing preselected, as before.

Additive only (a new table and a new nullable column): the master API on the same database
never names them.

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
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["payment_method_id"], ["payment_methods.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "idempotency_key", name="uq_labor_bulk_payment_batches_project_key"),
    )
    op.add_column("companies", sa.Column("default_payment_method_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_companies_default_payment_method_id",
        "companies",
        "payment_methods",
        ["default_payment_method_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_companies_default_payment_method_id", "companies", type_="foreignkey")
    op.drop_column("companies", "default_payment_method_id")
    op.drop_table("labor_bulk_payment_batches")
