"""Use cases for the weekly labor plan: planned jobs per day, with the actual outcome.

Maximum span of one list call is 31 days (a week plus margin for the month view).
"""

from datetime import date, datetime, timezone
from typing import List, Optional
from uuid import UUID, uuid4

from app.application.labor.ports import ILaborWeekPlanRepository
from app.domain.entities.labor_week_plan_item import LaborWeekPlanItem

MAX_RANGE_DAYS = 31
MAX_WORKERS_PER_ITEM = 50

_UNSET = object()


class LaborWeekPlanNotFound(Exception):
    """The item does not exist in this project."""


class LaborWeekPlanUseCases:
    def __init__(self, repo: ILaborWeekPlanRepository) -> None:
        self._repo = repo

    def list(self, project_id: UUID, date_from: date, date_to: date) -> List[LaborWeekPlanItem]:
        if date_to < date_from:
            raise ValueError("'to' must not be before 'from'")
        if (date_to - date_from).days > MAX_RANGE_DAYS:
            raise ValueError(f"Range too long (max {MAX_RANGE_DAYS} days)")
        return self._repo.list_by_range(project_id, date_from, date_to)

    def create(
        self,
        project_id: UUID,
        day: date,
        planned: str,
        *,
        created_by: Optional[UUID] = None,
        actual: Optional[str] = None,
        status: str = "planned",
        reason_code: Optional[str] = None,
        reason_note: Optional[str] = None,
        worker_ids: Optional[List[str]] = None,
        unplanned: bool = False,
        carried_from: Optional[UUID] = None,
    ) -> LaborWeekPlanItem:
        now = datetime.now(timezone.utc)
        item = LaborWeekPlanItem(
            id=uuid4(),
            project_id=project_id,
            date=day,
            planned=planned,
            actual=_clean(actual),
            status=status,
            reason_code=reason_code or None,
            reason_note=_clean(reason_note),
            worker_ids=_workers(worker_ids),
            unplanned=unplanned,
            carried_from=carried_from,
            position=self._repo.next_position(project_id, day),
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        return self._repo.save(item)

    def update(self, project_id: UUID, item_id: UUID, **changes) -> LaborWeekPlanItem:
        item = self._repo.get(project_id, item_id)
        if item is None:
            raise LaborWeekPlanNotFound(str(item_id))
        old_date = item.date
        for key, value in changes.items():
            if key in ("actual", "reason_note"):
                value = _clean(value)
            elif key == "worker_ids":
                value = _workers(value)
            elif key == "reason_code":
                value = value or None
            setattr(item, key, value)
        if item.date != old_date and "position" not in changes:
            item.position = self._repo.next_position(project_id, item.date)
        item.updated_at = datetime.now(timezone.utc)
        # Re-run the entity validation after the changes.
        item.__post_init__()
        return self._repo.save(item)

    def delete(self, project_id: UUID, item_id: UUID) -> None:
        if not self._repo.delete(project_id, item_id):
            raise LaborWeekPlanNotFound(str(item_id))


def _clean(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _workers(ids: Optional[List[str]]) -> List[str]:
    out: List[str] = []
    for raw in ids or []:
        sid = str(UUID(str(raw)))
        if sid not in out:
            out.append(sid)
    if len(out) > MAX_WORKERS_PER_ITEM:
        raise ValueError("Too many workers on one item")
    return out
