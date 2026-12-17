"""Weekly labor plan database models: tasks and their per-day entries."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.infrastructure.database.models.base import Base


class LaborWeekPlanItemModel(Base):
    """One task of the weekly plan, running over one or more days."""

    __tablename__ = "labor_week_plan_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    project_id = Column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    start_date = Column(Date, nullable=False, index=True)
    position = Column(Integer, nullable=False, default=0)
    title = Column(Text, nullable=False, default="")
    kind = Column(String(16), nullable=False, default="site")
    group_key = Column(String(64), nullable=True)
    planned_days = Column(Integer, nullable=True)
    qty_planned = Column(Numeric(12, 3), nullable=True)
    unit = Column(String(32), nullable=True)
    status = Column(String(16), nullable=False, default="unrated")
    reason_code = Column(String(16), nullable=True)
    reason_note = Column(Text, nullable=True)
    worker_ids = Column(JSON, nullable=False, default=list)
    # Legacy v1 columns (one job per day), kept so the v2 migration can be undone. Not read any more.
    actual = Column(Text, nullable=True)
    unplanned = Column(Boolean, nullable=False, default=False)
    carried_from = Column(UUID(as_uuid=True), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc)
    )

    entries = relationship(
        "LaborWeekPlanEntryModel",
        back_populates="item",
        cascade="all, delete-orphan",
        order_by="LaborWeekPlanEntryModel.date",
    )

    def __repr__(self) -> str:
        return f"<LaborWeekPlanItem project={self.project_id} start={self.start_date} title={self.title[:30]!r}>"


class LaborWeekPlanEntryModel(Base):
    """One day of a task: the quantity done that day, and why it was late."""

    __tablename__ = "labor_week_plan_entries"
    __table_args__ = (UniqueConstraint("item_id", "date", name="uq_labor_week_plan_entries_item_date"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    item_id = Column(
        UUID(as_uuid=True), ForeignKey("labor_week_plan_items.id", ondelete="CASCADE"), nullable=False, index=True
    )
    date = Column(Date, nullable=False, index=True)
    qty_actual = Column(Numeric(12, 3), nullable=True)
    reason_code = Column(String(16), nullable=True)
    reason_note = Column(Text, nullable=True)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc)
    )

    item = relationship("LaborWeekPlanItemModel", back_populates="entries")

    def __repr__(self) -> str:
        return f"<LaborWeekPlanEntry item={self.item_id} date={self.date} qty={self.qty_actual}>"
