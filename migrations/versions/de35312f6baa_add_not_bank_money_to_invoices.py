"""Add the flag "Không phải tiền NH" to invoices (S3-BE-10, bank credit rule A).

Owner, card of 2026-12-08 13:57Z, option A: a manual "Giải ngân" row (a release typed by a
user, not a cash advance, not an automatic row) may be flagged "not bank money". A flagged
row is not deducted from "Chưa giải ngân" (credit − unflagged manual releases − bank-refund
releases − ticked client payments). The flag lives on the row as WHEN and WHO:

- ``not_bank_money_at``: timestamp with time zone, nullable.
- ``not_bank_money_by``: nullable FK to users.id, ON DELETE SET NULL.

Both NULL = not flagged, so every existing row is unflagged: no backfill. Additive only (two
nullable columns, one foreign key): the master API on the same database never names them,
and its inserts leave them NULL. Only valid on manual releases (application layer).

Revision ID: de35312f6baa
Revises: f9c2c6b6dc71
Create Date: 2026-12-08 14:35:00.000000
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "de35312f6baa"
down_revision = "f9c2c6b6dc71"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("invoices", sa.Column("not_bank_money_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "invoices",
        sa.Column("not_bank_money_by", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_invoices_not_bank_money_by",
        "invoices",
        "users",
        ["not_bank_money_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_invoices_not_bank_money_by", "invoices", type_="foreignkey")
    op.drop_column("invoices", "not_bank_money_by")
    op.drop_column("invoices", "not_bank_money_at")
