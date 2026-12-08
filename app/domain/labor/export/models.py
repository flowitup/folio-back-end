"""DTOs for labor export: ExportFormat, ExportRange, ExportContext, MonthBucket."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Dict, List, Literal, Optional
from uuid import UUID

from app.application.labor.get_labor_summary import LaborSummaryResponse
from app.application.labor.labor_activity_usecases import LaborActivityDetail
from app.application.labor.labor_day_description_usecases import LaborDayDescriptionDetail
from app.application.labor.list_labor_entries import LaborEntryDetail

# Literal type alias — not a class, so no instantiation
ExportFormat = Literal["xlsx", "pdf"]


@dataclass(frozen=True)
class ExportRange:
    """Contiguous month range for export (both ends inclusive, first day of month)."""

    from_month: date  # first day of from-month  e.g. date(2026, 1, 1)
    to_month: date  # first day of to-month    e.g. date(2026, 3, 1)


@dataclass(frozen=True)
class ExportContext:
    """Metadata carried through the export pipeline.

    Single-worker mode is indicated by worker_name being set.
    worker_daily_rate carries the worker's base daily rate for display in headers.
    """

    project_name: str
    project_id: UUID
    range: ExportRange
    generated_at: datetime
    generated_by_email: str
    # Optional single-worker scope — None means project-wide export
    worker_name: Optional[str] = field(default=None)
    worker_daily_rate: Optional[Decimal] = field(default=None)
    # Language of the labels: "en" (default), "fr" or "vi".
    locale: str = "en"
    # Single-worker scope: the rates in force during the range, as (first day,
    # daily rate) in date order (the first one from the start of the range).
    # More than one when the rate changed, so the header does not suggest a
    # single rate the day costs contradict. Empty = use worker_daily_rate.
    worker_rate_periods: tuple = field(default=())


@dataclass(frozen=True)
class WorkerMonthPay:
    """The "Đã trả" and "Còn nợ" of one worker for one service month (S3-BE-7, B9).

    Both come from ``GetOwedWorkersUseCase`` (S3-BE-1): ``paid`` = the labor payments
    tagged with that worker and month, ``owed`` = max(0, earned − paid) of that month
    alone. A month stands alone: an overpaid month owes 0 and is never netted against
    another month, so the builders only add these figures up, they never derive them.
    """

    paid: Decimal
    owed: Decimal


NO_PAY = WorkerMonthPay(paid=Decimal("0"), owed=Decimal("0"))


@dataclass(frozen=True)
class MonthBucket:
    """All data for a single calendar month within an export range."""

    month: date  # first day of the month
    summary: LaborSummaryResponse
    daily_entries: List[LaborEntryDetail]
    # Project-level activity log for this month (date · title).
    # Default empty list keeps existing callers (wiring, tests) constructing MonthBucket
    # without this field still valid — frozen dataclass requires field(default_factory=...).
    activities: List[LaborActivityDetail] = field(default_factory=list)
    # Per-day free-text descriptions for this month (separate from activity title).
    # Default empty list keeps existing callers backward-compatible.
    day_descriptions: List[LaborDayDescriptionDetail] = field(default_factory=list)
    # "Đã trả" / "Còn nợ" per worker for this month, keyed by worker_id as in
    # summary.rows (str). A worker missing here was neither paid nor owed anything
    # for the month (NO_PAY). Default empty keeps older callers valid.
    pay: Dict[str, WorkerMonthPay] = field(default_factory=dict)

    def pay_of(self, worker_id: str) -> WorkerMonthPay:
        """The worker's "Đã trả" / "Còn nợ" for this month (zeros when none)."""
        return self.pay.get(str(worker_id), NO_PAY)
