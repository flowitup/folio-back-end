"""Legal lines and "Objet" on NEW quotes and invoices (S3-BE-3, C3, J3-012, J3-013).

plan.md §4.3, po.md §3 (owner card 3 = A):

- ``companies.legal_mentions``: JSON, not null, default ``{}`` (the same pattern as
  ``hidden_sections``). The keys are data (registry in app.domain.billing.legal_mentions),
  so a line the accountant adds later needs no migration.
- ``billing_documents.issuer_legal_mentions`` (JSON) and ``billing_documents.objet_text``
  (text), both nullable: the copy a NEW document takes when it is created, beside the
  existing ``issuer_*`` copies.

Every existing document keeps both new columns NULL, which means "print exactly as
before": no backfill, numbers and counters untouched. Additive only (three columns, no
key, no index): the master API on the same database never names them; its inserts leave
the document columns NULL and the company column at its server default ``{}``.

Revision ID: 5b3e9c1d7a42
Revises: de35312f6baa
Create Date: 2026-12-08 15:25:00.000000
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "5b3e9c1d7a42"
down_revision = "de35312f6baa"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "companies",
        sa.Column("legal_mentions", sa.JSON(), nullable=False, server_default="{}"),
    )
    op.add_column("billing_documents", sa.Column("issuer_legal_mentions", sa.JSON(), nullable=True))
    op.add_column("billing_documents", sa.Column("objet_text", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("billing_documents", "objet_text")
    op.drop_column("billing_documents", "issuer_legal_mentions")
    op.drop_column("companies", "legal_mentions")
