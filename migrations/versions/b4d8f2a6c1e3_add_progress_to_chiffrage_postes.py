"""add_progress_to_chiffrage_postes

Progress of each costing section: a four-step status and a free-text note,
with the time either last changed.

Revision ID: b4d8f2a6c1e3
Revises: a7c3e91d5b24
Create Date: 2026-12-08 00:10:00.000000

"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "b4d8f2a6c1e3"
down_revision = "a7c3e91d5b24"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("chiffrage_postes", sa.Column("status", sa.String(length=10), nullable=False, server_default="todo"))
    op.add_column("chiffrage_postes", sa.Column("progress_note", sa.Text(), nullable=True))
    op.add_column("chiffrage_postes", sa.Column("progress_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("chiffrage_postes", "progress_at")
    op.drop_column("chiffrage_postes", "progress_note")
    op.drop_column("chiffrage_postes", "status")
