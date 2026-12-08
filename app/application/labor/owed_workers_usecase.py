"""Who is still owed on a project ("Còn phải trả", owner card C4 = A, 2026-12-08).

The rule is the one the owner decided on 2026-10-18 and that mobile T-02 already applies
(``src/lib/labor/worker-salary-months.ts``), here once for every worker of the project:

- per worker and real service month: ``remaining = earned − paid``;
- a worker is owed the sum of the months whose ``remaining`` is above 0;
- overpaid months are summed on their own (``overpaid``) and never netted against another
  month;
- a labor payment with no service month settles no month: it is reported on its own
  (``unassigned_paid``);
- inactive workers who are owed are listed like the others.

``earned`` is what ``GET /labor-monthly-summary`` reports for the worker and month (priced
attendance plus the banked-hours bonus) and ``paid`` what ``GET /labor-payments-summary``
reports for the worker and service month: both are read through the same repository
methods as those routes, so every figure matches them to the cent. The joins happen here,
in ``Decimal``; the number of queries does not grow with the number of workers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Dict, List, Optional, Tuple
from uuid import UUID

from app.application.invoice.ports import IInvoiceRepository
from app.application.labor.ports import ILaborEntryRepository, IWorkerRepository
from app.domain.labor.banked_hours_bonus import bonus_for_banked_hours
from app.domain.time import business_today

ZERO = Decimal("0")
CENT = Decimal("0.01")


def _cents(value: Decimal) -> Decimal:
    """On the cent, as the summary routes serialize it: a sum read back as a float on SQLite
    must not leave a settled month owing a fraction of a cent."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class OwedMonth:
    """One real service month of one worker."""

    month: str  # "YYYY-MM"
    earned: Decimal
    paid: Decimal

    @property
    def remaining(self) -> Decimal:
        """Earned − paid; below 0 when the month was overpaid."""
        return self.earned - self.paid


@dataclass(frozen=True)
class OwedWorker:
    worker_id: UUID
    name: str
    is_active: bool
    owed: Decimal
    overpaid: Decimal
    unassigned_paid: Decimal
    months: List[OwedMonth] = field(default_factory=list)


@dataclass(frozen=True)
class OwedWorkersResult:
    as_of: date
    workers: List[OwedWorker]
    # Every worker of the project, those owed nothing included (whatever
    # ``include_settled`` says): the input of the project's month table (C3).
    all_workers: List[OwedWorker] = field(default_factory=list)

    @property
    def total_owed(self) -> Decimal:
        return sum((w.owed for w in self.workers), ZERO)


@dataclass(frozen=True)
class MonthRollup:
    """One service month of the project, all the given workers together."""

    month: str
    earned: Decimal
    paid: Decimal
    owed: Decimal
    overpaid: Decimal


@dataclass(frozen=True)
class MonthsRollup:
    """The project's month table (TL review C3, block 1 of the site page).

    Built from the same (worker, month) lines as the workers' list: per month, ``owed``
    adds the workers' months whose ``remaining`` is above 0 and ``overpaid`` the months
    paid beyond what they earned, never netted (``earned − paid`` is not ``owed`` as soon
    as one worker is overpaid). ``paid_without_month`` is the labor paid with no service
    month: it settles no month (T-03), which is why ``paid`` can differ from what was paid.
    """

    by_month: List[MonthRollup]
    earned: Decimal
    paid: Decimal
    owed: Decimal
    overpaid: Decimal
    paid_without_month: Decimal


def months_rollup(workers: List[OwedWorker]) -> MonthsRollup:
    """Add the workers' months together, oldest month first."""
    acc: Dict[str, List[Decimal]] = {}
    for worker in workers:
        for m in worker.months:
            row = acc.setdefault(m.month, [ZERO, ZERO, ZERO, ZERO])
            row[0] += m.earned
            row[1] += m.paid
            if m.remaining > 0:
                row[2] += m.remaining
            elif m.remaining < 0:
                row[3] += -m.remaining
    by_month = [MonthRollup(month, *acc[month]) for month in sorted(acc)]
    return MonthsRollup(
        by_month=by_month,
        earned=sum((r.earned for r in by_month), ZERO),
        paid=sum((r.paid for r in by_month), ZERO),
        owed=sum((r.owed for r in by_month), ZERO),
        overpaid=sum((r.overpaid for r in by_month), ZERO),
        paid_without_month=sum((w.unassigned_paid for w in workers), ZERO),
    )


@dataclass(frozen=True)
class GetOwedWorkersRequest:
    project_id: UUID
    # First day of the one service month to answer for (the C2 preview); None = every month.
    month: Optional[date] = None
    # Also list the workers who are owed nothing (every worker of the project).
    include_settled: bool = False


def _month_key(year: int, month: int) -> str:
    return f"{int(year):04d}-{int(month):02d}"


class GetOwedWorkersUseCase:
    """Per worker of a project: what is still owed, month by month, largest first."""

    def __init__(
        self,
        entry_repo: ILaborEntryRepository,
        invoice_repo: IInvoiceRepository,
        worker_repo: IWorkerRepository,
        today: Callable[[], date] = business_today,
    ) -> None:
        self._entries = entry_repo
        self._invoices = invoice_repo
        self._workers = worker_repo
        self._today = today

    def execute(self, request: GetOwedWorkersRequest) -> OwedWorkersResult:
        only_month = _month_key(request.month.year, request.month.month) if request.month else None

        # Earned per (worker, month): the labor-monthly-summary figure, bonus included
        # (same arithmetic as GetMonthlyLaborSummaryUseCase, kept in Decimal).
        earned: Dict[Tuple[str, str], Decimal] = {}
        names: Dict[str, str] = {}
        for row in self._entries.get_monthly_summary(project_id=request.project_id):
            key_month = _month_key(row.year, row.month)
            for sub in row.workers:
                wid = str(sub.worker_id)
                names.setdefault(wid, sub.worker_name)
                bonus = bonus_for_banked_hours(sub.banked_hours, sub.daily_rate)
                earned[(wid, key_month)] = earned.get((wid, key_month), ZERO) + sub.total_cost + bonus.cost

        # Paid per (worker, service month), and per worker for payments with no service month.
        paid: Dict[Tuple[str, str], Decimal] = {}
        unassigned: Dict[str, Decimal] = {}
        for bucket in self._invoices.get_labor_payments_summary(project_id=request.project_id):
            for line in bucket.workers:
                wid = str(line.worker_id)
                names.setdefault(wid, line.worker_name)
                if bucket.year is None or bucket.month is None:
                    unassigned[wid] = unassigned.get(wid, ZERO) + line.paid
                else:
                    key = (wid, _month_key(bucket.year, bucket.month))
                    paid[key] = paid.get(key, ZERO) + line.paid

        # Every worker of the project, inactive ones included, with the display name the
        # labor screens use (the linked person's name first).
        roster: Dict[str, Tuple[str, bool]] = {
            str(w.id): (w.person_name or w.name, bool(w.is_active))
            for w in self._workers.list_by_project(request.project_id, active_only=False)
        }

        months_by_worker: Dict[str, List[OwedMonth]] = {}
        for wid, month in sorted(set(earned) | set(paid)):
            if only_month is not None and month != only_month:
                continue
            months_by_worker.setdefault(wid, []).append(
                OwedMonth(
                    month=month,
                    earned=_cents(earned.get((wid, month), ZERO)),
                    paid=_cents(paid.get((wid, month), ZERO)),
                )
            )

        worker_ids = set(roster) | set(months_by_worker) | set(unassigned)
        everyone: List[OwedWorker] = []
        for wid in worker_ids:
            months = sorted(months_by_worker.get(wid, []), key=lambda m: m.month, reverse=True)
            owed = sum((m.remaining for m in months if m.remaining > 0), ZERO)
            name, is_active = roster.get(wid, (names.get(wid, ""), False))
            everyone.append(
                OwedWorker(
                    worker_id=UUID(wid),
                    name=name,
                    is_active=is_active,
                    owed=owed,
                    overpaid=sum((-m.remaining for m in months if m.remaining < 0), ZERO),
                    unassigned_paid=_cents(unassigned.get(wid, ZERO)),
                    months=months,
                )
            )

        everyone.sort(key=lambda w: (-w.owed, w.name.casefold(), str(w.worker_id)))
        workers = [w for w in everyone if w.owed > 0 or request.include_settled]
        return OwedWorkersResult(as_of=self._today(), workers=workers, all_workers=everyone)
