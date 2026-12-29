"""SQLAlchemy reads for the company overview (S3-BE-11): every read grouped by site.

Each method delegates to the function the site routes already use, in its grouped form, so
the company page and the site pages read one rule:

- ``spend``     → ``SqlAlchemyProjectSpentReader.sum_spent_by_projects`` (``GET /projects``);
- ``purses``    → ``SQLAlchemyInvoiceRepository.sum_funds_released_split_by_projects`` and
  ``sum_spent_split_by_projects`` (the invoice-list meta's per-project methods wrap them);
- ``refunds``   → ``SQLAlchemyInvoiceRepository.materials_services_refund_by_projects``
  (the "Hoàn tiền" summary's per-row rule);
- ``documents`` → the billing documents of the sites, one query, deserialized as the
  billing repository does (TTC totals from the domain document);
- ``workers``   → every worker row of the sites with its person (``workers.person_id`` →
  ``persons``), one query; the name is the person's, else the row's;
- ``personal_expenses`` → ``SQLAlchemyInvoiceRepository.personal_spend_rows_by_projects``
  (the rows of ``sum_spent_split``'s personal bucket), for the list "Chi bằng tiền cá nhân";
- ``company_persons`` → the persons of the company (``company_persons`` → ``persons``), for
  the rows without a person (PO W7-2 (c)).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Tuple
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.companies.labor_days import CompanyLaborDaysReaderPort, LaborDay
from app.application.companies.overview import OverviewSite, OverviewWorker, PurseSums
from app.application.companies.personal_expenses import CompanyPersonalExpensesReaderPort
from app.application.projects.ports import ProjectSpent
from app.domain.invoice.refund_channels import RefundLanes
from app.infrastructure.adapters.sqlalchemy_invoice import SQLAlchemyInvoiceRepository
from app.infrastructure.database.models.billing_document import BillingDocumentModel
from app.infrastructure.database.models.labor_entry import LaborEntryModel
from app.infrastructure.database.models.company_person import CompanyPersonModel
from app.infrastructure.database.models.person import PersonModel
from app.infrastructure.database.models.project import ProjectModel
from app.infrastructure.database.models.worker import WorkerModel
from app.infrastructure.database.repositories.sqlalchemy_project_spent_reader import SqlAlchemyProjectSpentReader
from app.infrastructure.database.serializers.billing_serializers import deserialize_orm_to_doc


class SqlAlchemyCompanyOverviewReader(CompanyLaborDaysReaderPort, CompanyPersonalExpensesReaderPort):
    def __init__(self, session: Session) -> None:
        self._session = session
        self._spent = SqlAlchemyProjectSpentReader(session)
        self._invoices = SQLAlchemyInvoiceRepository(session)

    def sites(self, company_id: UUID) -> List[OverviewSite]:
        rows = (
            self._session.query(ProjectModel.id, ProjectModel.name, ProjectModel.budget)
            .filter(ProjectModel.company_id == company_id)
            .all()
        )
        return [
            OverviewSite(id=r.id, name=r.name, budget=Decimal(str(r.budget)) if r.budget is not None else None)
            for r in rows
        ]

    def personal_expenses(self, project_ids: List[UUID]) -> Dict[UUID, List[Dict[str, Any]]]:
        """The rows of each site's personal purse spend (``CompanyPersonalExpensesReaderPort``)."""
        return self._invoices.personal_spend_rows_by_projects(project_ids)

    def spend(self, project_ids: List[UUID]) -> Dict[UUID, ProjectSpent]:
        return self._spent.sum_spent_by_projects(project_ids)

    def purses(self, project_ids: List[UUID]) -> Dict[UUID, PurseSums]:
        released = self._invoices.sum_funds_released_split_by_projects(project_ids)
        spent = self._invoices.sum_spent_split_by_projects(project_ids)
        zero = Decimal("0")
        out: Dict[UUID, PurseSums] = {}
        for pid in project_ids:
            rel_company, rel_personal, cash = released.get(pid, (zero, zero, zero))
            spent_company, spent_personal = spent.get(pid, (zero, zero))
            out[pid] = PurseSums(
                released_company=rel_company,
                released_personal=rel_personal,
                cash_advanced=cash,
                spent_company=spent_company,
                spent_personal=spent_personal,
            )
        return out

    def refunds(self, project_ids: List[UUID]) -> Dict[UUID, RefundLanes]:
        return self._invoices.materials_services_refund_by_projects(project_ids)

    def documents(self, project_ids: List[UUID]) -> Dict[UUID, List[Any]]:
        out: Dict[UUID, List[Any]] = {pid: [] for pid in project_ids}
        if not project_ids:
            return out
        stmt = select(BillingDocumentModel).where(BillingDocumentModel.project_id.in_(project_ids))
        for row in self._session.execute(stmt).scalars().all():
            out.setdefault(row.project_id, []).append(deserialize_orm_to_doc(row))
        return out

    def workers(self, project_ids: List[UUID]) -> Dict[UUID, Dict[UUID, OverviewWorker]]:
        out: Dict[UUID, Dict[UUID, OverviewWorker]] = {pid: {} for pid in project_ids}
        if not project_ids:
            return out
        rows = (
            self._session.query(
                WorkerModel.id,
                WorkerModel.project_id,
                WorkerModel.name,
                WorkerModel.person_id,
                PersonModel.name.label("person_name"),
            )
            .outerjoin(PersonModel, PersonModel.id == WorkerModel.person_id)
            .filter(WorkerModel.project_id.in_(project_ids))
            .all()
        )
        for r in rows:
            if r.person_id is not None:
                who = OverviewWorker(row_id=str(r.id), person_id=str(r.person_id), name=r.person_name or r.name)
            else:
                who = OverviewWorker(row_id=str(r.id), person_id=None, name=r.name)
            out.setdefault(r.project_id, {})[r.id] = who
        return out

    def labor_days(self, project_ids: List[UUID], start: date, end: date) -> List[LaborDay]:
        if not project_ids:
            return []
        rows = (
            self._session.query(
                WorkerModel.project_id,
                LaborEntryModel.worker_id,
                LaborEntryModel.date,
                LaborEntryModel.shift_type,
                LaborEntryModel.supplement_hours,
            )
            .join(WorkerModel, WorkerModel.id == LaborEntryModel.worker_id)
            .filter(
                WorkerModel.project_id.in_(project_ids),
                LaborEntryModel.status == "validated",
                LaborEntryModel.date >= start,
                LaborEntryModel.date <= end,
            )
            .all()
        )
        return [LaborDay(r.project_id, r.worker_id, r.date, r.shift_type, r.supplement_hours or 0) for r in rows]

    def company_persons(self, company_id: UUID) -> List[Tuple[str, str]]:
        rows = (
            self._session.query(PersonModel.id, PersonModel.name)
            .join(CompanyPersonModel, CompanyPersonModel.person_id == PersonModel.id)
            .filter(CompanyPersonModel.company_id == company_id)
            .distinct()
            .all()
        )
        return [(str(r.id), r.name) for r in rows]

    def reset(self) -> None:
        self._session.rollback()
