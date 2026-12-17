"""Weekly labor plan domain entities: a multi-day task and its per-day entries."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

KINDS = ("site", "owner")
# Final rating of a task, set by hand once for the whole task (never suggested).
STATUSES = ("unrated", "achieved", "acceptable", "not_achieved", "skipped")
# An owner task is only done (achieved) or not done (unrated).
OWNER_STATUSES = ("unrated", "achieved")
# Ratings that must come with a reason.
STATUSES_NEEDING_REASON = ("acceptable", "not_achieved")
REASON_CODES = ("materials", "weather", "labor", "drawings", "client", "other")

MAX_TITLE = 500
MAX_UNIT = 32
MAX_GROUP = 64
MAX_PLANNED_DAYS = 60
MAX_ENTRIES_PER_ITEM = 60


@dataclass(slots=True)
class LaborWeekPlanEntry:
    """What happened on one day of a task: the quantity done that day and why it was late."""

    id: UUID
    item_id: UUID
    date: date
    qty_actual: Optional[Decimal] = None
    reason_code: Optional[str] = None
    reason_note: Optional[str] = None
    note: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    def __post_init__(self) -> None:
        if self.qty_actual is not None and self.qty_actual < 0:
            raise ValueError("Quantity must not be negative")
        if self.reason_code is not None and self.reason_code not in REASON_CODES:
            raise ValueError(f"Invalid reason: {self.reason_code}")


@dataclass(slots=True)
class LaborWeekPlanItem:
    """One task of a project's weekly plan, running over one or more days.

    ``kind`` is ``site`` (work of the crew, may carry a planned quantity and a
    unit) or ``owner`` (the boss's own logistics: only done / not done, no
    quantity). ``entries`` hold one row per day of the task; the total actual
    quantity is their sum. ``status`` is the final rating, set by hand once for
    the whole task. ``group`` is a category: one of the default keys or a free
    name typed by the user.
    """

    id: UUID
    project_id: UUID
    title: str
    start_date: date
    created_at: datetime
    updated_at: datetime
    kind: str = "site"
    group: Optional[str] = None
    planned_days: Optional[int] = None
    qty_planned: Optional[Decimal] = None
    unit: Optional[str] = None
    worker_ids: List[str] = field(default_factory=list)
    status: str = "unrated"
    reason_code: Optional[str] = None
    reason_note: Optional[str] = None
    position: int = 0
    created_by: Optional[UUID] = None
    entries: List[LaborWeekPlanEntry] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        self.title = (self.title or "").strip()
        if not self.title:
            raise ValueError("Title must not be empty")
        if len(self.title) > MAX_TITLE:
            raise ValueError("Title too long")
        if self.kind not in KINDS:
            raise ValueError(f"Invalid kind: {self.kind}")
        if self.status not in STATUSES:
            raise ValueError(f"Invalid status: {self.status}")
        if self.reason_code is not None and self.reason_code not in REASON_CODES:
            raise ValueError(f"Invalid reason: {self.reason_code}")
        if self.planned_days is not None and not 1 <= self.planned_days <= MAX_PLANNED_DAYS:
            raise ValueError(f"planned_days must be between 1 and {MAX_PLANNED_DAYS}")
        if self.qty_planned is not None and self.qty_planned < 0:
            raise ValueError("Planned quantity must not be negative")
        if self.unit is not None and len(self.unit) > MAX_UNIT:
            raise ValueError("Unit too long")
        if self.group is not None and len(self.group) > MAX_GROUP:
            raise ValueError("Group too long")
        if self.kind == "owner":
            if self.status not in OWNER_STATUSES:
                raise ValueError("An owner task is only done or not done")
            if self.qty_planned is not None or self.unit is not None or self.planned_days is not None:
                raise ValueError("An owner task has no quantity, unit or planned days")
            if any(e.qty_actual is not None for e in self.entries):
                raise ValueError("An owner task has no quantity")
        if len(self.entries) > MAX_ENTRIES_PER_ITEM:
            raise ValueError("Too many days on one task")

    @property
    def qty_actual_total(self) -> Optional[Decimal]:
        """Sum of the days' quantities; None when no day has one."""
        values = [e.qty_actual for e in self.entries if e.qty_actual is not None]
        return sum(values, Decimal(0)) if values else None

    @property
    def over_plan(self) -> bool:
        """More was done than planned (the star)."""
        total = self.qty_actual_total
        return self.qty_planned is not None and total is not None and total > self.qty_planned

    def entry_on(self, day: date) -> Optional[LaborWeekPlanEntry]:
        return next((e for e in self.entries if e.date == day), None)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, LaborWeekPlanItem):
            return NotImplemented
        return self.id == other.id

    def __hash__(self) -> int:
        return hash(self.id)
