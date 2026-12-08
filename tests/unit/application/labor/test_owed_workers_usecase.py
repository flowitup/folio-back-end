"""GetOwedWorkersUseCase with in-memory repositories: the rule alone, no database."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from app.application.invoice.ports import LaborPaymentsMonthRow, LaborPaymentsWorkerRow
from app.application.labor.owed_workers_usecase import GetOwedWorkersRequest, GetOwedWorkersUseCase
from app.application.labor.ports import MonthlyLaborSummaryRow, MonthlyWorkerSubRow

D = Decimal
SON, LAN = uuid4(), uuid4()


@dataclass
class _Worker:
    id: UUID
    name: str
    is_active: bool = True
    person_name: str | None = None


class _Entries:
    def __init__(self, rows):
        self.rows = rows

    def get_monthly_summary(self, project_id):
        return self.rows


class _Invoices:
    def __init__(self, rows):
        self.rows = rows

    def get_labor_payments_summary(self, project_id):
        return self.rows


class _Workers:
    def __init__(self, workers):
        self.workers = workers

    def list_by_project(self, project_id, active_only=True):
        assert active_only is False, "inactive workers who are owed must be listed too"
        return self.workers


def _month(year, month, *subs):
    return MonthlyLaborSummaryRow(year=year, month=month, total_days=D("0"), total_cost=D("0"), workers=list(subs))


def _sub(worker_id, cost, banked=0, rate="0"):
    return MonthlyWorkerSubRow(
        worker_id=worker_id,
        worker_name="from summary",
        days_worked=D("1"),
        total_cost=D(cost),
        banked_hours=banked,
        daily_rate=D(rate),
    )


def _paid(year, month, *lines):
    return LaborPaymentsMonthRow(
        year=year,
        month=month,
        workers=[
            LaborPaymentsWorkerRow(worker_id=w, worker_name="from payments", paid=D(p), invoice_count=1)
            for w, p in lines
        ],
        unassigned_paid=D("0"),
        unassigned_count=0,
        company_paid=D("0"),
        personal_paid=D("0"),
    )


def _run(entries, payments, workers, **kwargs):
    usecase = GetOwedWorkersUseCase(
        _Entries(entries), _Invoices(payments), _Workers(workers), today=lambda: date(2026, 12, 8)
    )
    return usecase.execute(GetOwedWorkersRequest(project_id=uuid4(), **kwargs))


def test_a_sum_read_back_as_a_float_leaves_no_fraction_of_a_cent_owed():
    """SQLite can hand a sum back as 0.30000000000000004: a settled month stays settled."""
    result = _run(
        [_month(2026, 11, _sub(SON, "0.30000000000000004"))],
        [_paid(2026, 11, (SON, "0.30"))],
        [_Worker(SON, "Sơn")],
    )
    assert result.workers == []
    assert result.total_owed == D("0")


def test_the_banked_hours_bonus_counts_in_what_was_earned():
    # 8 banked hours at 100 €/day earn one bonus day, as on labor-monthly-summary.
    result = _run([_month(2026, 11, _sub(SON, "500.00", banked=8, rate="100"))], [], [_Worker(SON, "Sơn")])
    assert [(w.owed, w.months[0].earned) for w in result.workers] == [(D("600.00"), D("600.00"))]


def test_the_person_name_comes_first_and_ties_go_by_name():
    result = _run(
        [_month(2026, 11, _sub(SON, "100.00"), _sub(LAN, "100.00"))],
        [],
        [_Worker(SON, "worker row", person_name="Sơn"), _Worker(LAN, "Lan")],
    )
    assert [w.name for w in result.workers] == ["Lan", "Sơn"]
    assert result.as_of == date(2026, 12, 8)
