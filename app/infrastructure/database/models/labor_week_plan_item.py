"""Weekly labor plan item database model."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import JSON, Boolean, Column, Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID

from app.infrastructure.database.models.base import Base


class LaborWeekPlanItemModel(Base):
    """One planned job on one day (project-level weekly plan with actuals)."""

    __tablename__ = "labor_week_plan_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    project_id = Column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    date = Column(Date, nullable=False, index=True)
    position = Column(Integer, nullable=False, default=0)
    planned = Column(Text, nullable=False, default="")
    actual = Column(Text, nullable=True)
    status = Column(String(16), nullable=False, default="planned")
    reason_code = Column(String(16), nullable=True)
    reason_note = Column(Text, nullable=True)
    worker_ids = Column(JSON, nullable=False, default=list)
    unplanned = Column(Boolean, nullable=False, default=False)
    carried_from = Column(UUID(as_uuid=True), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc)
    )

    def __repr__(self) -> str:
        return f"<LaborWeekPlanItem project={self.project_id} date={self.date} planned={self.planned[:30]!r}>"
