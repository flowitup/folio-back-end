"""labor week plan v2: multi-day tasks with per-day entries

A plan item becomes ONE task running over several days:
  - ``date`` -> ``start_date``, ``planned`` -> ``title``;
  - new columns kind / group_key / planned_days / qty_planned / unit;
  - new table ``labor_week_plan_entries`` (one row per day of a task);
  - the status becomes the final rating:
      done -> achieved, partial -> acceptable, skipped -> skipped, planned -> unrated.

Every existing row becomes a one-day task with one entry on its date; the old
free-text ``actual`` goes to that entry's ``note``. The v1 columns ``actual``,
``unplanned`` and ``carried_from`` stay in place (unused) so the downgrade
gives the v1 rows back.

Downgrade is lossy only for what v1 cannot hold: a multi-day task collapses to
one row on its start date, quantities / units / groups / kinds are dropped and
``not_achieved`` reads as ``partial``.

Plain SQL only, so ``flask db upgrade --sql`` (offline) renders the whole thing.

Revision ID: b9e3f4a5c6d7
Revises: a7c1d2e3f4b5
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b9e3f4a5c6d7"
down_revision = "a7c1d2e3f4b5"
branch_labels = None
depends_on = None

ITEMS = "labor_week_plan_items"
ENTRIES = "labor_week_plan_entries"

UPGRADE_STATUS_SQL = f"""
UPDATE {ITEMS} SET status = CASE status
    WHEN 'done' THEN 'achieved'
    WHEN 'partial' THEN 'acceptable'
    WHEN 'skipped' THEN 'skipped'
    ELSE 'unrated'
END
"""

DOWNGRADE_STATUS_SQL = f"""
UPDATE {ITEMS} SET status = CASE status
    WHEN 'achieved' THEN 'done'
    WHEN 'acceptable' THEN 'partial'
    WHEN 'not_achieved' THEN 'partial'
    WHEN 'skipped' THEN 'skipped'
    ELSE 'planned'
END
"""

# One entry per old row, on its day, carrying the old free-text "actual".
# The id is derived from the item's id, so the statement is repeatable.
COPY_ENTRIES_SQL = f"""
INSERT INTO {ENTRIES} (id, item_id, date, note, created_at, updated_at)
SELECT md5(id::text || '-v1-entry')::uuid, id, start_date, NULLIF(btrim(actual), ''), created_at, updated_at
FROM {ITEMS}
"""

# v1 allowed an empty text on an "unplanned" job; a v2 task always has a title.
FILL_TITLE_SQL = f"""
UPDATE {ITEMS}
SET title = COALESCE(NULLIF(btrim(left(actual, 500)), ''), '—')
WHERE btrim(title) = ''
"""

# Back to v1: the note of the task's first day is what "actual" held.
RESTORE_ACTUAL_SQL = f"""
UPDATE {ITEMS} AS i
SET actual = COALESCE(e.note, i.actual)
FROM (
    SELECT DISTINCT ON (item_id) item_id, note
    FROM {ENTRIES}
    ORDER BY item_id, date
) AS e
WHERE e.item_id = i.id
"""


def upgrade() -> None:
    op.alter_column(ITEMS, "date", new_column_name="start_date")
    op.alter_column(ITEMS, "planned", new_column_name="title")
    op.execute("ALTER INDEX ix_labor_week_plan_items_date RENAME TO ix_labor_week_plan_items_start_date")
    op.add_column(ITEMS, sa.Column("kind", sa.String(length=16), nullable=False, server_default="site"))
    op.add_column(ITEMS, sa.Column("group_key", sa.String(length=64), nullable=True))
    op.add_column(ITEMS, sa.Column("planned_days", sa.Integer(), nullable=True))
    op.add_column(ITEMS, sa.Column("qty_planned", sa.Numeric(12, 3), nullable=True))
    op.add_column(ITEMS, sa.Column("unit", sa.String(length=32), nullable=True))

    op.create_table(
        ENTRIES,
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("qty_actual", sa.Numeric(12, 3), nullable=True),
        sa.Column("reason_code", sa.String(length=16), nullable=True),
        sa.Column("reason_note", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["item_id"], [f"{ITEMS}.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("item_id", "date", name="uq_labor_week_plan_entries_item_date"),
    )
    op.create_index("ix_labor_week_plan_entries_item_id", ENTRIES, ["item_id"])
    op.create_index("ix_labor_week_plan_entries_date", ENTRIES, ["date"])

    op.execute(COPY_ENTRIES_SQL)
    op.execute(FILL_TITLE_SQL)
    op.execute(UPGRADE_STATUS_SQL)
    op.alter_column(ITEMS, "status", server_default="unrated")


def downgrade() -> None:
    op.execute(RESTORE_ACTUAL_SQL)
    op.execute(DOWNGRADE_STATUS_SQL)
    op.alter_column(ITEMS, "status", server_default="planned")

    op.drop_index("ix_labor_week_plan_entries_date", table_name=ENTRIES)
    op.drop_index("ix_labor_week_plan_entries_item_id", table_name=ENTRIES)
    op.drop_table(ENTRIES)

    op.drop_column(ITEMS, "unit")
    op.drop_column(ITEMS, "qty_planned")
    op.drop_column(ITEMS, "planned_days")
    op.drop_column(ITEMS, "group_key")
    op.drop_column(ITEMS, "kind")
    op.execute("ALTER INDEX ix_labor_week_plan_items_start_date RENAME TO ix_labor_week_plan_items_date")
    op.alter_column(ITEMS, "title", new_column_name="planned")
    op.alter_column(ITEMS, "start_date", new_column_name="date")
