"""SQLAlchemy implementation of the weekly labor plan repository."""

from datetime import date
from typing import List, Optional
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.application.labor.ports import ILaborWeekPlanRepository
from app.domain.entities.labor_week_plan_item import LaborWeekPlanItem
from app.infrastructure.database.models.labor_week_plan_item import LaborWeekPlanItemModel


class SQLAlchemyLaborWeekPlanRepository(ILaborWeekPlanRepository):
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_by_range(self, project_id: UUID, date_from: date, date_to: date) -> List[LaborWeekPlanItem]:
        rows = (
            self._session.query(LaborWeekPlanItemModel)
            .filter(
                LaborWeekPlanItemModel.project_id == project_id,
                LaborWeekPlanItemModel.date >= date_from,
                LaborWeekPlanItemModel.date <= date_to,
            )
            .order_by(LaborWeekPlanItemModel.date.asc(), LaborWeekPlanItemModel.position.asc())
            .all()
        )
        return [self._to_entity(r) for r in rows]

    def get(self, project_id: UUID, item_id: UUID) -> Optional[LaborWeekPlanItem]:
        row = self._session.query(LaborWeekPlanItemModel).filter_by(id=item_id, project_id=project_id).first()
        return self._to_entity(row) if row else None

    def next_position(self, project_id: UUID, day: date) -> int:
        top = (
            self._session.query(func.max(LaborWeekPlanItemModel.position))
            .filter(LaborWeekPlanItemModel.project_id == project_id, LaborWeekPlanItemModel.date == day)
            .scalar()
        )
        return 0 if top is None else int(top) + 1

    def save(self, item: LaborWeekPlanItem) -> LaborWeekPlanItem:
        row = self._session.get(LaborWeekPlanItemModel, item.id)
        if row is None:
            row = LaborWeekPlanItemModel(id=item.id, project_id=item.project_id, created_by=item.created_by)
            row.created_at = item.created_at
            self._session.add(row)
        row.date = item.date
        row.position = item.position
        row.planned = item.planned
        row.actual = item.actual
        row.status = item.status
        row.reason_code = item.reason_code
        row.reason_note = item.reason_note
        row.worker_ids = list(item.worker_ids)
        row.unplanned = item.unplanned
        row.carried_from = item.carried_from
        row.updated_at = item.updated_at
        self._session.commit()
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
            date=m.date,
            planned=m.planned or "",
            actual=m.actual,
            status=m.status,
            reason_code=m.reason_code,
            reason_note=m.reason_note,
            worker_ids=list(m.worker_ids or []),
            unplanned=bool(m.unplanned),
            carried_from=m.carried_from,
            position=m.position or 0,
            created_by=m.created_by,
            created_at=m.created_at,
            updated_at=m.updated_at,
        )
