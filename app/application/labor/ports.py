"""Labor repository ports."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Dict, List, Optional, Tuple
from uuid import UUID

from app.domain.entities.worker import Worker
from app.domain.entities.labor_entry import LaborEntry
from app.domain.entities.labor_activity import LaborActivity
from app.domain.entities.labor_day_description import LaborDayDescription
from app.domain.entities.labor_week_plan_item import LaborWeekPlanItem
from app.domain.entities.labor_payment_note import LaborPaymentNote
from app.domain.entities.labor_month_closure import LaborMonthClosure, LaborMonthClosureEdit
from app.domain.entities.worker_rate_change import WorkerRateChange


@dataclass
class LaborSummaryRow:
    """Aggregated labor cost per worker."""

    worker_id: UUID
    worker_name: str
    # SUM of shift_multipliers — full=1.0, half=0.5, overtime=1.5.
    # Decimal so a mix of full + half cleanly produces 2.5 (not 3) and
    # cost / days_worked == daily_rate for non-override rows.
    days_worked: Decimal
    total_cost: Decimal
    banked_hours: int = 0  # sum of supplement_hours for this worker over the period
    daily_rate: Decimal = Decimal(
        "0"
    )  # resolved bonus rate — worker's latest effective rate as of date_to (base-rate fallback); used for bonus-day cost
    # (banked hours, bonus rate) per calendar month of the period. The bonus rule rounds
    # banked hours per month, so a period spanning months is priced month by month, as
    # the monthly rollup and the export do. None: the whole period is one month.
    banked_months: Optional[List[Tuple[int, Decimal]]] = None


@dataclass
class MonthlyWorkerSubRow:
    """Per-worker breakdown within a single (year, month) bucket."""

    worker_id: UUID
    worker_name: str
    # Same fractional semantics as LaborSummaryRow.days_worked above.
    days_worked: Decimal
    total_cost: Decimal
    banked_hours: int = 0  # sum of supplement_hours for this worker in this month
    daily_rate: Decimal = Decimal(
        "0"
    )  # resolved bonus rate — worker's latest rate effective on or before the month's last day
    # The worker's rate on the month's first day; differs from daily_rate when the
    # rate changed during the month.
    month_start_rate: Decimal = Decimal("0")


@dataclass
class CrossProjectConflictEntry:
    """One other-project entry that conflicts with the target project's
    proposed log on a given date (Phase 4).

    Returned as a sub-row inside CrossProjectConflict.entries — a single
    Person can be active in multiple other projects, so we group by
    Person and list each conflicting entry separately.
    """

    project_id: UUID
    project_name: str
    shift_type: Optional[str]
    supplement_hours: int


@dataclass
class CrossProjectConflict:
    """Grouped conflict description for one Person (Phase 4)."""

    person_id: UUID
    person_name: str
    entries: List["CrossProjectConflictEntry"]


@dataclass
class MonthlyLaborSummaryRow:
    """Aggregated labor cost per (year, month) across every worker on a project.

    Used by the Summary tab to render a year-grouped monthly breakdown when
    no specific month is selected. Each row also carries the per-worker
    sub-rows so the FE can render them inline under the month header
    without an extra round trip.

    ``total_cost`` is the priced attendance only; the banked-hours bonus is
    priced by the use case from each sub-row's banked_hours, exactly as the
    per-worker summary does, so both endpoints report one earned total.
    """

    year: int
    month: int
    # SUM of per-worker days_worked for the month — fractional, since
    # individual rows may be half-days. See LaborSummaryRow.days_worked
    # for the multiplier table. Supplement-only rows are excluded.
    total_days: Decimal
    total_cost: Decimal
    workers: List[MonthlyWorkerSubRow]


@dataclass
class PendingAttendanceItem:
    """One item awaiting a manager in the bell: a worker-submitted day (``attendance_pending``)
    or a worker's change request on a validated day (``attendance_change``, with ``proposed_*``)."""

    entry_id: UUID
    project_id: UUID
    project_name: str
    worker_id: UUID
    worker_name: str
    date: date
    shift_type: Optional[str]
    supplement_hours: int
    note: Optional[str]
    submitted_at: datetime
    kind: str = "attendance_pending"
    proposed_shift_type: Optional[str] = None
    proposed_supplement_hours: Optional[int] = None
    proposed_note: Optional[str] = None


class IPendingAttendanceQuery(ABC):
    """Read port: pending entries the given user is allowed to validate.

    A user validates a project's entries when they can read the project
    (owner or member) AND hold ``project:manage_labor`` there — through
    their membership role or a global role (``*:*`` and ``project:*`` count).
    """

    @abstractmethod
    def list_pending_for_validator(
        self,
        user_id: UUID,
        limit: int = 100,
        *,
        company_id: Optional[UUID] = None,
        project_id: Optional[UUID] = None,
    ) -> List[PendingAttendanceItem]:
        """Newest submissions first (date DESC, submitted_at DESC), capped at ``limit``.

        ``company_id``/``project_id`` narrow the SQL ``WHERE`` clause itself (never
        applied after the fact) — a caller scoped to one company/project must never have
        ``limit`` spent on another company's rows before its own are even considered.
        """
        ...


class IWorkerRepository(ABC):
    """Port for worker persistence operations."""

    @abstractmethod
    def create(self, worker: Worker) -> Worker:
        """Create a new worker. Returns created worker."""
        ...

    @abstractmethod
    def find_by_id(self, worker_id: UUID) -> Optional[Worker]:
        """Find worker by ID. Returns None if not found."""
        ...

    @abstractmethod
    def list_by_project(self, project_id: UUID, active_only: bool = True) -> List[Worker]:
        """List workers for a project."""
        ...

    @abstractmethod
    def find_by_project_and_user(self, project_id: UUID, user_id: UUID) -> Optional[Worker]:
        """The worker linked to ``user_id`` on ``project_id`` (any is_active), or None."""
        ...

    @abstractmethod
    def update(self, worker: Worker) -> Worker:
        """Update existing worker."""
        ...

    @abstractmethod
    def soft_delete(self, worker_id: UUID) -> bool:
        """Soft delete worker (set is_active=False). Returns True if updated."""
        ...

    @abstractmethod
    def unlink_user(self, project_ids: List[UUID], user_id: UUID) -> int:
        """Clear ``user_id`` on the user's workers of these projects (flush only, no commit)."""
        ...


class ILaborEntryRepository(ABC):
    """Port for labor entry persistence operations."""

    @abstractmethod
    def create(self, entry: LaborEntry) -> LaborEntry:
        """Create a new labor entry. Raises DuplicateEntryError if exists."""
        ...

    @abstractmethod
    def find_by_id(self, entry_id: UUID) -> Optional[LaborEntry]:
        """Find entry by ID. Returns None if not found."""
        ...

    @abstractmethod
    def list_by_project(
        self,
        project_id: UUID,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        worker_id: Optional[UUID] = None,
        limit: Optional[int] = None,
        status: Optional[str] = None,
    ) -> List[LaborEntry]:
        """List entries for a project with optional filters.

        When ``limit`` is set, returns at most that many rows ordered by date
        descending — i.e. the most recent ``limit`` entries.
        When ``status`` is set, returns only entries in that validation status;
        None returns every status (the attendance table shows pending rows).
        """
        ...

    @abstractmethod
    def update(self, entry: LaborEntry) -> LaborEntry:
        """Update existing entry."""
        ...

    @abstractmethod
    def delete(self, entry_id: UUID) -> bool:
        """Delete entry. Returns True if deleted."""
        ...

    @abstractmethod
    def get_summary(
        self,
        project_id: UUID,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        worker_id: Optional[UUID] = None,
    ) -> List[LaborSummaryRow]:
        """Get aggregated labor summary per worker — validated entries only.

        When worker_id is provided, only that worker's rows are returned.
        """
        ...

    @abstractmethod
    def get_monthly_summary(
        self,
        project_id: UUID,
    ) -> List[MonthlyLaborSummaryRow]:
        """Aggregate validated labor totals per (year, month) for the whole project.

        Ordered (year DESC, month DESC) — most recent month first.
        """
        ...

    @abstractmethod
    def find_cross_project_conflicts(
        self,
        project_id: UUID,
        date: date,
        person_ids: Optional[List[UUID]] = None,
    ) -> List[CrossProjectConflict]:
        """Find labor entries on ``date`` for Persons that are also active
        on the target ``project_id``, but logged inside *other* projects
        within the same company (Phase 4).

        When ``person_ids`` is provided, results are limited to those
        Persons; otherwise every active worker on the target project is
        considered.

        Ordered by ``person_name`` ASC then ``project_name`` ASC for
        deterministic output. Returns an empty list when no conflicts.
        """
        ...


class IWorkerRateChangeRepository(ABC):
    """Port for worker rate-change persistence operations.

    ``upsert`` inserts or updates by (worker_id, effective_date) so callers
    can use the same endpoint to both create and correct a rate for a given date.
    ``list_by_worker`` / ``list_by_workers`` always return rows ordered
    effective_date DESC so the first match in a scan is the most recent.
    """

    @abstractmethod
    def upsert(self, rc: WorkerRateChange) -> WorkerRateChange:
        """Insert or update the rate change keyed by (worker_id, effective_date)."""
        ...

    @abstractmethod
    def list_by_worker(self, worker_id: UUID) -> List[WorkerRateChange]:
        """Return all rate changes for one worker, effective_date DESC."""
        ...

    @abstractmethod
    def list_by_workers(self, worker_ids: List[UUID]) -> Dict[UUID, List[WorkerRateChange]]:
        """Return rate changes for multiple workers in a single query.

        Keys are worker_id; values are lists ordered effective_date DESC.
        Workers with no rate changes are absent from the dict.
        """
        ...

    @abstractmethod
    def find_by_id(self, rc_id: UUID) -> Optional[WorkerRateChange]:
        """Return the rate change by primary key, or None."""
        ...

    @abstractmethod
    def delete(self, rc_id: UUID) -> bool:
        """Delete the rate change. Returns True if deleted, False if not found."""
        ...


class ILaborActivityRepository(ABC):
    """Port for labor activity persistence operations."""

    @abstractmethod
    def create(self, activity: LaborActivity) -> LaborActivity: ...

    @abstractmethod
    def find_by_id(self, activity_id: UUID) -> Optional[LaborActivity]: ...

    @abstractmethod
    def list_by_project(
        self,
        project_id: UUID,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
    ) -> List[LaborActivity]:
        """List activities for a project, ordered by date DESC then created_at DESC."""
        ...

    @abstractmethod
    def update(self, activity: LaborActivity) -> LaborActivity: ...

    @abstractmethod
    def delete(self, activity_id: UUID) -> bool: ...


class ILaborPaymentNoteRepository(ABC):
    """Port for labor payment note persistence.

    One note per (project_id, worker_id, month). Blank notes are handled at the
    use-case layer by calling delete instead of upsert.
    """

    @abstractmethod
    def find(self, project_id: UUID, worker_id: UUID, month: date) -> Optional[LaborPaymentNote]:
        """Return the note for (project_id, worker_id, month), or None if absent."""
        ...

    @abstractmethod
    def upsert(self, entity: LaborPaymentNote) -> LaborPaymentNote:
        """Insert the note, or update the text of the existing row for the same key."""
        ...

    @abstractmethod
    def list_by_project(self, project_id: UUID, month: Optional[date] = None) -> List[LaborPaymentNote]:
        """Return the project's notes, only those of ``month`` when given."""
        ...

    @abstractmethod
    def delete(self, project_id: UUID, worker_id: UUID, month: date) -> bool:
        """Delete the note for (project_id, worker_id, month). Returns True if deleted."""
        ...


class ILaborMonthClosureRepository(ABC):
    """Port for closed labor months ("Chốt tháng") and the writes recorded after closing.

    One closure per (project_id, month); ``month`` is the first day of the month.
    Reopening deletes the closure together with its recorded edits.
    """

    @abstractmethod
    def find(self, project_id: UUID, month: date) -> Optional[LaborMonthClosure]:
        """Return the closure of (project_id, month), or None while the month is open."""
        ...

    @abstractmethod
    def list_by_project(self, project_id: UUID, months: Optional[List[date]] = None) -> List[LaborMonthClosure]:
        """Return the project's closures, only those of ``months`` when given."""
        ...

    @abstractmethod
    def create(self, closure: LaborMonthClosure) -> LaborMonthClosure:
        """Insert the closure; when the month is already closed, return the existing row."""
        ...

    @abstractmethod
    def delete(self, project_id: UUID, month: date) -> bool:
        """Delete the closure (and its edits). Returns True if a closure was deleted."""
        ...

    @abstractmethod
    def add_edits(self, edits: List[LaborMonthClosureEdit]) -> None:
        """Persist writes recorded against closed months."""
        ...

    @abstractmethod
    def list_edits(self, closure_ids: List[UUID]) -> Dict[UUID, List[LaborMonthClosureEdit]]:
        """{closure_id: edits, oldest first} for the given closures."""
        ...

    @abstractmethod
    def user_names(self, user_ids: List[UUID]) -> Dict[UUID, str]:
        """Display label (name, else phone, else e-mail) of each account."""
        ...

    @abstractmethod
    def worker_names(self, worker_ids: List[UUID]) -> Dict[UUID, str]:
        """Display name of each worker."""
        ...


class ILaborDayDescriptionRepository(ABC):
    """Port for labor day description persistence operations.

    One description per (project_id, date). Upsert semantics: blank description
    is handled at the use-case layer by calling delete_by_date instead of upsert.
    """

    @abstractmethod
    def find_by_project_and_date(self, project_id: UUID, description_date: date) -> Optional[LaborDayDescription]:
        """Return the description for (project_id, date), or None if absent."""
        ...

    @abstractmethod
    def upsert(self, entity: LaborDayDescription) -> LaborDayDescription:
        """Insert or update the description keyed by (project_id, date).

        If a row exists for (project_id, date), update its description, updated_at.
        Otherwise insert a new row.
        """
        ...

    @abstractmethod
    def list_by_range(
        self,
        project_id: UUID,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
    ) -> List[LaborDayDescription]:
        """Return descriptions for a project, optionally bounded by an inclusive
        date range. When a bound is None it is not applied (all history).

        Ordered by date ASC for deterministic export output.
        """
        ...

    @abstractmethod
    def delete_by_date(self, project_id: UUID, description_date: date) -> bool:
        """Delete the description for (project_id, date). Returns True if deleted."""
        ...


class ILaborWeekPlanRepository(ABC):
    """Port for the weekly labor plan (multi-day tasks with per-day entries)."""

    @abstractmethod
    def list_by_range(self, project_id: UUID, date_from: date, date_to: date) -> List[LaborWeekPlanItem]:
        """Tasks of a project with at least one day in the inclusive range, each with ALL its entries.

        Ordered by start date then position.
        """
        ...

    @abstractmethod
    def get(self, project_id: UUID, item_id: UUID) -> Optional[LaborWeekPlanItem]:
        """One task of the project (with its entries), or None."""
        ...

    @abstractmethod
    def next_position(self, project_id: UUID) -> int:
        """Position for a new task at the end of the project's plan."""
        ...

    @abstractmethod
    def custom_groups(self, project_id: UUID) -> List[str]:
        """Distinct group values used by the project's tasks, sorted."""
        ...

    @abstractmethod
    def save(self, item: LaborWeekPlanItem) -> LaborWeekPlanItem:
        """Insert or update a task and replace its entries by the entity's."""
        ...

    @abstractmethod
    def delete(self, project_id: UUID, item_id: UUID) -> bool:
        """Delete a task and its entries. True if a row was deleted."""
        ...
