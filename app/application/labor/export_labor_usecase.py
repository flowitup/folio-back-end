"""ExportLaborUseCase — orchestrates multi-month summary + daily entries → file bytes."""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Dict, List, Optional
from uuid import UUID

from app.application.labor.get_labor_summary import GetLaborSummaryUseCase, GetLaborSummaryRequest
from app.application.labor.labor_activity_usecases import ListLaborActivitiesUseCase, ListLaborActivitiesRequest
from app.application.labor.labor_day_description_usecases import (
    ListLaborDayDescriptionsUseCase,
    ListLaborDayDescriptionsRequest,
)
from app.application.labor.list_labor_entries import ListLaborEntriesUseCase, ListLaborEntriesRequest
from app.application.labor.owed_workers_usecase import GetOwedWorkersRequest, GetOwedWorkersUseCase
from app.application.labor.ports import IWorkerRepository, ILaborEntryRepository, IWorkerRateChangeRepository
from app.application.projects.ports import IProjectRepository
from app.domain.entities.project import project_display_label, project_export_heading
from app.domain.entities.worker import worker_display_name
from app.domain.exceptions.labor_exceptions import WorkerNotFoundError
from app.domain.exceptions.project_exceptions import ProjectNotFoundError
from app.domain.labor.export.labels import t as export_label
from app.domain.labor.export.models import ExportContext, ExportFormat, ExportRange, MonthBucket, WorkerMonthPay


@dataclass
class ExportLaborRequest:
    """Input DTO for the export use case."""

    project_id: UUID
    from_month: str  # YYYY-MM  e.g. "2026-01"
    to_month: str  # YYYY-MM  e.g. "2026-03"
    format: ExportFormat  # "xlsx" | "pdf"
    acting_user_email: str
    # Optional: when set, scopes entire export to a single worker
    worker_id: Optional[UUID] = field(default=None)
    # Label language of the file: "en" (default), "fr" or "vi".
    locale: str = "en"


@dataclass
class ExportLaborResult:
    """Output DTO returned to the API layer."""

    content: bytes
    filename: str  # e.g. "labor-downtown-office-tower-2026-01-to-2026-03.xlsx"
    mime_type: str  # e.g. "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _parse_yyyy_mm(s: str) -> date:
    """Parse 'YYYY-MM' string to date with day=1."""
    y, m = int(s[:4]), int(s[5:7])
    return date(y, m, 1)


def _enumerate_months(from_d: date, to_d: date) -> List[date]:
    """Return list of first-of-month dates, inclusive on both ends."""
    months: List[date] = []
    cur = from_d.replace(day=1)
    end = to_d.replace(day=1)
    while cur <= end:
        months.append(cur)
        # Advance to next month
        if cur.month == 12:
            cur = date(cur.year + 1, 1, 1)
        else:
            cur = date(cur.year, cur.month + 1, 1)
    return months


def _month_bounds(m: date) -> tuple[date, date]:
    """Return (first_day, last_day) for the month of the given date."""
    first = m.replace(day=1)
    last_day = calendar.monthrange(m.year, m.month)[1]
    last = date(m.year, m.month, last_day)
    return first, last


class ExportLaborUseCase:
    """Orchestrate multi-month labor data into a downloadable file.

    Permission check is delegated to the route layer (@require_permission("project:read")).
    This use-case only validates project existence.
    """

    def __init__(
        self,
        worker_repo: IWorkerRepository,
        entry_repo: ILaborEntryRepository,
        summary_usecase: GetLaborSummaryUseCase,
        list_entries_usecase: ListLaborEntriesUseCase,
        project_repo: IProjectRepository,
        # Optional: when set, fetches the project activity log per month and
        # attaches it to MonthBucket.activities for the PDF Day log section.
        # Default None → no activities fetched → empty list; keeps existing
        # wiring and tests green without modification.
        list_activities_usecase: Optional[ListLaborActivitiesUseCase] = None,
        # Optional: when set, fetches per-day descriptions per month and
        # attaches to MonthBucket.day_descriptions for the PDF Day log section.
        # Default None → no descriptions fetched → empty list; keeps backward compat.
        list_day_descriptions_usecase: Optional[ListLaborDayDescriptionsUseCase] = None,
        # Optional: resolves the header rate from the worker's effective-dated
        # timeline. Default None → falls back to the base rate, keeping older
        # wiring and tests working unchanged.
        rate_change_repo: Optional[IWorkerRateChangeRepository] = None,
        # Optional: the per-month "Đã trả" / "Còn nợ" of each worker (S3-BE-7, B9), read
        # from the S3-BE-1 use case so the rule lives in one place. Default None → the
        # two columns read 0,00 (older wiring and tests).
        owed_workers_usecase: Optional[GetOwedWorkersUseCase] = None,
    ) -> None:
        self._worker_repo = worker_repo
        self._entry_repo = entry_repo
        self._summary_usecase = summary_usecase
        self._list_entries_usecase = list_entries_usecase
        self._project_repo = project_repo
        self._list_activities_usecase = list_activities_usecase
        self._list_day_descriptions_usecase = list_day_descriptions_usecase
        self._rate_change_repo = rate_change_repo
        self._owed_workers_usecase = owed_workers_usecase

    def _pay_by_month(self, project_id: UUID, worker_id: Optional[UUID]) -> Dict[str, Dict[str, WorkerMonthPay]]:
        """{"YYYY-MM": {worker_id: WorkerMonthPay}} from GetOwedWorkersUseCase (S3-BE-1).

        ``include_settled`` keeps every worker and month with an earned or a paid amount,
        so a settled month reads "Đã trả" = its payments and "Còn nợ" = 0,00. "Còn nợ" is
        max(0, earned − paid) of that month alone: no carry-over between months.
        """
        if self._owed_workers_usecase is None:
            return {}
        result = self._owed_workers_usecase.execute(GetOwedWorkersRequest(project_id=project_id, include_settled=True))
        by_month: Dict[str, Dict[str, WorkerMonthPay]] = {}
        for w in result.workers:
            if worker_id is not None and w.worker_id != worker_id:
                continue
            for m in w.months:
                remaining = m.remaining
                by_month.setdefault(m.month, {})[str(w.worker_id)] = WorkerMonthPay(
                    paid=m.paid, owed=remaining if remaining > 0 else Decimal("0")
                )
        return by_month

    def _header_rate(self, worker, to_d: date):
        """Rate to print in the export header: the one in force at the end of the range.

        The day costs in the body are priced from the effective-dated timeline, so
        printing the worker's base rate here would contradict them after a raise.
        Falls back to the base rate when no change applies or no repo is wired.
        """
        if worker is None:
            return None
        if self._rate_change_repo is None:
            return worker.daily_rate
        range_end = _month_bounds(to_d)[1]
        # Repository contract: rows come back ordered effective_date DESC.
        for rc in self._rate_change_repo.list_by_worker(worker.id):
            if rc.effective_date <= range_end:
                return rc.daily_rate
        return worker.daily_rate

    def _rate_periods(self, worker, from_d: date, to_d: date) -> tuple:
        """Rates in force during the range, as ((first day, daily rate), ...) in date order.

        The first period starts at the beginning of the range with the rate in force
        that day; each rate change inside the range opens a new period. Consecutive
        equal rates are merged. Empty when no worker or no repo is wired.
        """
        if worker is None or self._rate_change_repo is None:
            return ()
        range_start = _month_bounds(from_d)[0]
        range_end = _month_bounds(to_d)[1]
        changes = sorted(self._rate_change_repo.list_by_worker(worker.id), key=lambda rc: rc.effective_date)
        start_rate = worker.daily_rate
        for rc in changes:
            if rc.effective_date <= range_start:
                start_rate = rc.daily_rate
        periods = [(range_start, start_rate)]
        for rc in changes:
            if range_start < rc.effective_date <= range_end and rc.daily_rate != periods[-1][1]:
                periods.append((rc.effective_date, rc.daily_rate))
        return tuple(periods)

    def execute(self, req: ExportLaborRequest) -> ExportLaborResult:
        """Generate export file.

        Args:
            req: ExportLaborRequest with project_id, from_month, to_month, format,
                 acting_user_email, and optional worker_id for single-worker scope.

        Returns:
            ExportLaborResult with raw bytes, filename, and MIME type.

        Raises:
            ProjectNotFoundError: if project does not exist.
            WorkerNotFoundError: if worker_id is set but worker does not exist or
                belongs to a different project.
        """
        # 1. Resolve project — raises ProjectNotFoundError if absent
        project = self._project_repo.find_by_id(req.project_id)
        if project is None:
            raise ProjectNotFoundError(str(req.project_id))

        # 2. Optionally resolve worker (single-worker scope)
        worker = None
        if req.worker_id is not None:
            worker = self._worker_repo.find_by_id(req.worker_id)
            if worker is None or worker.project_id != req.project_id:
                raise WorkerNotFoundError(str(req.worker_id))
            # A deactivated worker stays exportable: their history (and any
            # balance still owed) is exactly what the export is for.

        # 3. Parse month boundaries
        from_d = _parse_yyyy_mm(req.from_month)
        to_d = _parse_yyyy_mm(req.to_month)

        # 4. Build per-month buckets
        pay_by_month = self._pay_by_month(req.project_id, req.worker_id)
        buckets: List[MonthBucket] = []
        for month_first in _enumerate_months(from_d, to_d):
            month_start, month_end = _month_bounds(month_first)

            summary = self._summary_usecase.execute(
                GetLaborSummaryRequest(
                    project_id=req.project_id,
                    date_from=month_start,
                    date_to=month_end,
                    worker_id=req.worker_id,
                )
            )

            daily_entries = self._list_entries_usecase.execute(
                ListLaborEntriesRequest(
                    project_id=req.project_id,
                    date_from=month_start,
                    date_to=month_end,
                    worker_id=req.worker_id,
                    status="validated",
                )
            )

            # Sort daily entries by date then worker_name for deterministic output
            daily_entries.sort(key=lambda e: (e.date, e.worker_name))

            # Fetch project activity log for this month when the use-case is wired in.
            # Activities are project-level (not per-worker) and sorted by date then
            # created_at for deterministic ordering regardless of insertion order.
            activities = []
            if self._list_activities_usecase is not None:
                activities = self._list_activities_usecase.execute(
                    ListLaborActivitiesRequest(
                        project_id=req.project_id,
                        date_from=month_start,
                        date_to=month_end,
                    )
                )
                activities.sort(key=lambda a: (a.date, a.created_at))

            # Fetch per-day descriptions for this month when the use-case is wired in.
            # Descriptions are project-level and sorted by date ASC.
            day_descriptions = []
            if self._list_day_descriptions_usecase is not None:
                day_descriptions = self._list_day_descriptions_usecase.execute(
                    ListLaborDayDescriptionsRequest(
                        project_id=req.project_id,
                        date_from=month_start,
                        date_to=month_end,
                    )
                )

            buckets.append(
                MonthBucket(
                    month=month_first,
                    summary=summary,
                    daily_entries=daily_entries,
                    activities=activities,
                    day_descriptions=day_descriptions,
                    pay=pay_by_month.get(f"{month_first.year:04d}-{month_first.month:02d}", {}),
                )
            )

        # 5. Build export context
        # Name first, as the apps show projects (project_display_label); the heading adds the
        # site address. The file name uses the label alone.
        project_label = project_display_label(project)
        context = ExportContext(
            project_name=project_export_heading(project),
            project_id=req.project_id,
            range=ExportRange(from_month=from_d, to_month=to_d),
            generated_at=datetime.now(timezone.utc),
            generated_by_email=req.acting_user_email,
            worker_name=worker_display_name(worker.person_name, worker.name) if worker is not None else None,
            worker_daily_rate=self._header_rate(worker, to_d),
            worker_rate_periods=self._rate_periods(worker, from_d, to_d),
            locale=req.locale,
        )

        # 6. Dispatch to builder
        from app.domain.labor.export.format import slugify_project_name, slugify_worker_name

        if req.format == "xlsx":
            from app.domain.labor.export.xlsx_builder import build_xlsx

            file_bytes = build_xlsx(context, buckets)
            mime_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ext = "xlsx"
        else:  # pdf
            from app.domain.labor.export.pdf_builder import build_pdf

            file_bytes = build_pdf(context, buckets)
            mime_type = "application/pdf"
            ext = "pdf"

        # 7. Generate filename
        project_slug = slugify_project_name(project_label, str(project.id))
        prefix = export_label(req.locale, "file_prefix")
        if worker is not None:
            worker_slug = slugify_worker_name(worker_display_name(worker.person_name, worker.name), str(worker.id))
            filename = f"{prefix}-{project_slug}-{worker_slug}-{req.from_month}-to-{req.to_month}.{ext}"
        else:
            filename = f"{prefix}-{project_slug}-{req.from_month}-to-{req.to_month}.{ext}"

        return ExportLaborResult(
            content=file_bytes,
            filename=filename,
            mime_type=mime_type,
        )
