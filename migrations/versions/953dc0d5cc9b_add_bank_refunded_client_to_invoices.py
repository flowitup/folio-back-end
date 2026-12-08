"""Add the tick "Ngân hàng đã hoàn cho khách" to invoices (S3-BE-6, bank credit rule A).

Owner, card option A (2026-12-08): "Chưa giải ngân" = credit − manual releases − bank-refund
releases − client payments ticked "the bank refunded the client". The tick lives on the
client-payment row (the automatic release of a paid facture) as WHEN and WHO:

- ``bank_refunded_client_at``: timestamp with time zone, nullable.
- ``bank_refunded_client_by``: nullable FK to users.id, ON DELETE SET NULL.

Both NULL = not ticked, so every existing row is unticked: no backfill. Additive only (two
nullable columns, one foreign key): the master API on the same database never names them,
and its inserts leave them NULL. Only valid on client-payment rows (application layer).

Revision ID: 953dc0d5cc9b
Revises: c4e1a9d27f50
Create Date: 2026-12-08 12:20:00.000000
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "953dc0d5cc9b"
down_revision = "c4e1a9d27f50"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("invoices", sa.Column("bank_refunded_client_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "invoices",
        sa.Column("bank_refunded_client_by", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_invoices_bank_refunded_client_by",
        "invoices",
        "users",
        ["bank_refunded_client_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_invoices_bank_refunded_client_by", "invoices", type_="foreignkey")
    op.drop_column("invoices", "bank_refunded_client_by")
    op.drop_column("invoices", "bank_refunded_client_at")
