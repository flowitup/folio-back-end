"""Weekly labor plan item domain entity."""

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import List, Optional
from uuid import UUID

STATUSES = ("planned", "done", "partial", "skipped")
REASON_CODES = ("materials", "weather", "labor", "drawings", "client", "other")


@dataclass(slots=True)
class LaborWeekPlanItem:
    """One planned job on one day of a project's weekly plan.

    ``planned`` is what was intended; ``actual`` is a free-text note of what
    really happened. ``status`` tells how the day went (planned = not logged
    yet). ``unplanned`` marks work done that was not in the plan (planned is
    then allowed to be empty). ``worker_ids`` is the optional list of workers
    assigned to the job.
    """

    id: UUID
    project_id: UUID
    date: date
    planned: str
    created_at: datetime
    updated_at: datetime
    actual: Optional[str] = None
    status: str = "planned"
    reason_code: Optional[str] = None
    reason_note: Optional[str] = None
    worker_ids: List[str] = field(default_factory=list)
    unplanned: bool = False
    carried_from: Optional[UUID] = None
    position: int = 0
    created_by: Optional[UUID] = None

    def __post_init__(self) -> None:
        self.planned = (self.planned or "").strip()
        if not self.planned and not self.unplanned:
            raise ValueError("Planned work must not be empty")
        if self.status not in STATUSES:
            raise ValueError(f"Invalid status: {self.status}")
        if self.reason_code is not None and self.reason_code not in REASON_CODES:
            raise ValueError(f"Invalid reason: {self.reason_code}")

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, LaborWeekPlanItem):
            return NotImplemented
        return self.id == other.id

    def __hash__(self) -> int:
        return hash(self.id)
