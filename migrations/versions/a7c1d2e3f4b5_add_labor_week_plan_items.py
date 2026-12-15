"""add labor_week_plan_items

Revision ID: a7c1d2e3f4b5
Revises: 5b3e9c1d7a42
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a7c1d2e3f4b5"
down_revision = "5b3e9c1d7a42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "labor_week_plan_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("planned", sa.Text(), nullable=False, server_default=""),
        sa.Column("actual", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="planned"),
        sa.Column("reason_code", sa.String(length=16), nullable=True),
        sa.Column("reason_note", sa.Text(), nullable=True),
        sa.Column("worker_ids", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("unplanned", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("carried_from", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_labor_week_plan_items_project_id", "labor_week_plan_items", ["project_id"])
    op.create_index("ix_labor_week_plan_items_date", "labor_week_plan_items", ["date"])


def downgrade() -> None:
    op.drop_index("ix_labor_week_plan_items_date", table_name="labor_week_plan_items")
    op.drop_index("ix_labor_week_plan_items_project_id", table_name="labor_week_plan_items")
    op.drop_table("labor_week_plan_items")
