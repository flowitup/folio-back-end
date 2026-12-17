"""Use cases for the weekly labor plan: multi-day tasks with a quantity logged per day.

A task is created once and runs over one or more days; each day is an entry
(quantity done that day, why it was late). "Thêm ngày" adds an entry. The
final rating is set by hand, once for the whole task; "acceptable" and
"not_achieved" must come with a reason.

Maximum span of one list call is 31 days (a week plus margin for the month view).
"""

from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, List, Optional
from uuid import UUID, uuid4

from app.application.labor.ports import ILaborWeekPlanRepository
from app.domain.entities.labor_week_plan_item import (
    MAX_ENTRIES_PER_ITEM,
    STATUSES_NEEDING_REASON,
    LaborWeekPlanEntry,
    LaborWeekPlanItem,
)

MAX_RANGE_DAYS = 31
MAX_WORKERS_PER_ITEM = 50
MAX_QTY = Decimal("999999999")
_QTY_STEP = Decimal("0.001")
SUNDAY = 6

# Fields of a task a caller may change directly.
_ITEM_FIELDS = ("title", "group", "planned_days", "qty_planned", "unit", "worker_ids", "position")


class LaborWeekPlanNotFound(Exception):
    """The task (or the day of the task) does not exist in this project."""


class LaborWeekPlanUseCases:
    def __init__(self, repo: ILaborWeekPlanRepository) -> None:
        self._repo = repo

    # ---- Read ----

    def list(self, project_id: UUID, date_from: date, date_to: date) -> List[LaborWeekPlanItem]:
        if date_to < date_from:
            raise ValueError("'to' must not be before 'from'")
        if (date_to - date_from).days > MAX_RANGE_DAYS:
            raise ValueError(f"Range too long (max {MAX_RANGE_DAYS} days)")
        return self._repo.list_by_range(project_id, date_from, date_to)

    def groups(self, project_id: UUID) -> List[str]:
        return self._repo.custom_groups(project_id)

    # ---- Tasks ----

    def create(
        self,
        project_id: UUID,
        title: str,
        start_date: date,
        *,
        created_by: Optional[UUID] = None,
        kind: str = "site",
        group: Optional[str] = None,
        planned_days: Optional[int] = None,
        qty_planned: Any = None,
        unit: Optional[str] = None,
        worker_ids: Optional[List[str]] = None,
    ) -> LaborWeekPlanItem:
        now = datetime.now(timezone.utc)
        item_id = uuid4()
        item = LaborWeekPlanItem(
            id=item_id,
            project_id=project_id,
            title=title,
            start_date=start_date,
            kind=kind,
            group=_clean(group),
            planned_days=planned_days,
            qty_planned=_qty(qty_planned),
            unit=_clean(unit),
            worker_ids=_workers(worker_ids),
            position=self._repo.next_position(project_id),
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        # One entry per planned day (one when no duration is given). Sundays are
        # skipped, except when the task starts on one.
        for day in _working_days(start_date, planned_days or 1):
            item.entries.append(
                LaborWeekPlanEntry(id=uuid4(), item_id=item_id, date=day, created_at=now, updated_at=now)
            )
        return self._repo.save(item)

    def update(self, project_id: UUID, item_id: UUID, **changes: Any) -> LaborWeekPlanItem:
        item = self._get(project_id, item_id)
        for key in _ITEM_FIELDS:
            if key not in changes:
                continue
            value = changes[key]
            if key in ("group", "unit"):
                value = _clean(value)
            elif key == "worker_ids":
                value = _workers(value)
            elif key == "qty_planned":
                value = _qty(value)
            elif key in ("title", "position") and value is None:
                continue
            setattr(item, key, value)

        if changes.get("start_date") is not None and changes["start_date"] != item.start_date:
            # Moving the task moves every day of it by the same number of days.
            delta = changes["start_date"] - item.start_date
            item.entries = [_moved(e, e.date + delta) for e in item.entries]
            item.start_date = changes["start_date"]

        if any(k in changes for k in ("status", "reason_code", "reason_note")):
            if changes.get("status") is not None:
                item.status = changes["status"]
            if "reason_code" in changes:
                item.reason_code = changes["reason_code"] or None
            if "reason_note" in changes:
                item.reason_note = _clean(changes["reason_note"])
            _check_rating(item)

        return self._save(item)

    def delete(self, project_id: UUID, item_id: UUID) -> None:
        if not self._repo.delete(project_id, item_id):
            raise LaborWeekPlanNotFound(str(item_id))

    # ---- Days of a task ----

    def upsert_entry(self, project_id: UUID, item_id: UUID, day: date, **changes: Any) -> LaborWeekPlanItem:
        """Log a day of the task, adding the day when the task does not have it yet ("Thêm ngày")."""
        item = self._get(project_id, item_id)
        now = datetime.now(timezone.utc)
        entry = item.entry_on(day)
        if entry is None:
            if len(item.entries) >= MAX_ENTRIES_PER_ITEM:
                raise ValueError("Too many days on one task")
            entry = LaborWeekPlanEntry(id=uuid4(), item_id=item.id, date=day, created_at=now)
            item.entries.append(entry)
        if "qty_actual" in changes:
            entry.qty_actual = _qty(changes["qty_actual"])
        if "reason_code" in changes:
            entry.reason_code = changes["reason_code"] or None
        if "reason_note" in changes:
            entry.reason_note = _clean(changes["reason_note"])
        if "note" in changes:
            entry.note = _clean(changes["note"])
        entry.updated_at = now
        entry.__post_init__()
        return self._save(item)

    def delete_entry(self, project_id: UUID, item_id: UUID, day: date) -> LaborWeekPlanItem:
        item = self._get(project_id, item_id)
        entry = item.entry_on(day)
        if entry is None:
            raise LaborWeekPlanNotFound(f"{item_id}@{day.isoformat()}")
        if len(item.entries) == 1:
            raise ValueError("A task keeps at least one day; delete the task instead")
        item.entries.remove(entry)
        return self._save(item)

    def shift(self, project_id: UUID, item_id: UUID, from_date: date) -> LaborWeekPlanItem:
        """Push the days of the task dated ``from_date`` or later one working day forward.

        Used when a day is added to another task on a day this one already
        occupies and the user chose to push this one.
        """
        item = self._get(project_id, item_id)
        item.entries = [_moved(e, _next_working_day(e.date)) if e.date >= from_date else e for e in item.entries]
        return self._save(item)

    # ---- Internals ----

    def _get(self, project_id: UUID, item_id: UUID) -> LaborWeekPlanItem:
        item = self._repo.get(project_id, item_id)
        if item is None:
            raise LaborWeekPlanNotFound(str(item_id))
        return item

    def _save(self, item: LaborWeekPlanItem) -> LaborWeekPlanItem:
        item.entries.sort(key=lambda e: e.date)
        if len({e.date for e in item.entries}) != len(item.entries):
            raise ValueError("Two days of the task fall on the same date")
        # The task starts on its first day.
        item.start_date = item.entries[0].date
        item.updated_at = datetime.now(timezone.utc)
        item.validate()
        return self._repo.save(item)


def _check_rating(item: LaborWeekPlanItem) -> None:
    """A rating that says "not as planned" must say why; "achieved"/"unrated" carry no reason."""
    if item.status in STATUSES_NEEDING_REASON:
        if not item.reason_code:
            raise ValueError("A reason is required for this rating")
        if item.reason_code == "other" and not item.reason_note:
            raise ValueError("A note is required when the reason is 'other'")
    elif item.status in ("unrated", "achieved"):
        item.reason_code = None
        item.reason_note = None


def _moved(entry: LaborWeekPlanEntry, day: date) -> LaborWeekPlanEntry:
    """The same day's log on another date (a new row: see the repository's save)."""
    return LaborWeekPlanEntry(
        id=uuid4(),
        item_id=entry.item_id,
        date=day,
        qty_actual=entry.qty_actual,
        reason_code=entry.reason_code,
        reason_note=entry.reason_note,
        note=entry.note,
        created_at=entry.created_at,
        updated_at=datetime.now(timezone.utc),
    )


def _next_working_day(day: date) -> date:
    nxt = day + timedelta(days=1)
    return nxt + timedelta(days=1) if nxt.weekday() == SUNDAY else nxt


def _working_days(start: date, count: int) -> List[date]:
    days = [start]
    while len(days) < count:
        days.append(_next_working_day(days[-1]))
    return days


def _clean(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _qty(value: Any) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        qty = Decimal(str(value))
    except (InvalidOperation, ValueError) as e:
        raise ValueError("Invalid quantity") from e
    if not qty.is_finite() or qty < 0 or qty > MAX_QTY:
        raise ValueError("Invalid quantity")
    return qty.quantize(_QTY_STEP, rounding=ROUND_HALF_UP)


def _workers(ids: Optional[List[str]]) -> List[str]:
    out: List[str] = []
    for raw in ids or []:
        sid = str(UUID(str(raw)))
        if sid not in out:
            out.append(sid)
    if len(out) > MAX_WORKERS_PER_ITEM:
        raise ValueError("Too many workers on one item")
    return out
