"""SQLAlchemy implementation of the weekly labor plan repository."""

from datetime import date
from typing import List, Optional
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from app.application.labor.ports import ILaborWeekPlanRepository
from app.domain.entities.labor_week_plan_item import LaborWeekPlanEntry, LaborWeekPlanItem
from app.infrastructure.database.models.labor_week_plan_item import (
    LaborWeekPlanEntryModel,
    LaborWeekPlanItemModel,
)


class SQLAlchemyLaborWeekPlanRepository(ILaborWeekPlanRepository):
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_by_range(self, project_id: UUID, date_from: date, date_to: date) -> List[LaborWeekPlanItem]:
        in_range = (
            self._session.query(LaborWeekPlanEntryModel.item_id)
            .filter(LaborWeekPlanEntryModel.date >= date_from, LaborWeekPlanEntryModel.date <= date_to)
            .subquery()
        )
        rows = (
            self._session.query(LaborWeekPlanItemModel)
            .options(selectinload(LaborWeekPlanItemModel.entries))
            .filter(
                LaborWeekPlanItemModel.project_id == project_id,
                LaborWeekPlanItemModel.id.in_(self._session.query(in_range.c.item_id)),
            )
            .order_by(
                LaborWeekPlanItemModel.start_date.asc(),
                LaborWeekPlanItemModel.position.asc(),
                LaborWeekPlanItemModel.created_at.asc(),
            )
            .all()
        )
        return [self._to_entity(r) for r in rows]

    def get(self, project_id: UUID, item_id: UUID) -> Optional[LaborWeekPlanItem]:
        row = self._session.query(LaborWeekPlanItemModel).filter_by(id=item_id, project_id=project_id).first()
        return self._to_entity(row) if row else None

    def next_position(self, project_id: UUID) -> int:
        top = (
            self._session.query(func.max(LaborWeekPlanItemModel.position))
            .filter(LaborWeekPlanItemModel.project_id == project_id)
            .scalar()
        )
        return 0 if top is None else int(top) + 1

    def custom_groups(self, project_id: UUID) -> List[str]:
        rows = (
            self._session.query(LaborWeekPlanItemModel.group_key)
            .filter(LaborWeekPlanItemModel.project_id == project_id, LaborWeekPlanItemModel.group_key.isnot(None))
            .distinct()
            .all()
        )
        return sorted(r[0] for r in rows if r[0])

    def save(self, item: LaborWeekPlanItem) -> LaborWeekPlanItem:
        row = self._session.get(LaborWeekPlanItemModel, item.id)
        if row is None:
            row = LaborWeekPlanItemModel(id=item.id, project_id=item.project_id, created_by=item.created_by)
            row.created_at = item.created_at
            self._session.add(row)
        row.start_date = item.start_date
        row.position = item.position
        row.title = item.title
        row.kind = item.kind
        row.group_key = item.group
        row.planned_days = item.planned_days
        row.qty_planned = item.qty_planned
        row.unit = item.unit
        row.status = item.status
        row.reason_code = item.reason_code
        row.reason_note = item.reason_note
        row.worker_ids = list(item.worker_ids)
        row.updated_at = item.updated_at

        # Days that left the task go first (a moved day gets a new id), so the
        # (item, date) uniqueness never sees the old and the new row together.
        keep = {e.id for e in item.entries}
        existing = {e.id: e for e in row.entries}
        gone = [e for eid, e in existing.items() if eid not in keep]
        if gone:
            for e in gone:
                row.entries.remove(e)
            self._session.flush()
        for entry in item.entries:
            erow = existing.get(entry.id)
            if erow is None:
                erow = LaborWeekPlanEntryModel(id=entry.id, date=entry.date)
                erow.created_at = entry.created_at
                row.entries.append(erow)
            erow.date = entry.date
            erow.qty_actual = entry.qty_actual
            erow.reason_code = entry.reason_code
            erow.reason_note = entry.reason_note
            erow.note = entry.note
            erow.updated_at = entry.updated_at
        self._session.commit()
        self._session.refresh(row)
        return self._to_entity(row)

    def delete(self, project_id: UUID, item_id: UUID) -> bool:
        row = self._session.query(LaborWeekPlanItemModel).filter_by(id=item_id, project_id=project_id).first()
        if row is None:
            return False
        self._session.delete(row)
        self._session.commit()
        return True

    @staticmethod
    def _to_entity(m: LaborWeekPlanItemModel) -> LaborWeekPlanItem:
        return LaborWeekPlanItem(
            id=m.id,
            project_id=m.project_id,
            title=m.title or "—",
            start_date=m.start_date,
            kind=m.kind or "site",
            group=m.group_key,
            planned_days=m.planned_days,
            qty_planned=m.qty_planned,
            unit=m.unit,
            status=m.status,
            reason_code=m.reason_code,
            reason_note=m.reason_note,
            worker_ids=list(m.worker_ids or []),
            position=m.position or 0,
            created_by=m.created_by,
            created_at=m.created_at,
            updated_at=m.updated_at,
            entries=[
                LaborWeekPlanEntry(
                    id=e.id,
                    item_id=e.item_id,
                    date=e.date,
                    qty_actual=e.qty_actual,
                    reason_code=e.reason_code,
                    reason_note=e.reason_note,
                    note=e.note,
                    created_at=e.created_at,
                    updated_at=e.updated_at,
                )
                for e in sorted(m.entries, key=lambda e: e.date)
            ],
        )
